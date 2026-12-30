#!/usr/bin/env python3
"""Safe, deterministic CLI entrypoint for Multi-Document Comparison & Comparability Synthesis."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from doc_synthesis_lab.corpus_loader import CorpusDiscovery, VerbatimAnchorIndex  # noqa: E402
from doc_synthesis_lab.matrix_comparator import SixAxisComparabilityEngine  # noqa: E402
from doc_synthesis_lab.schema_models import RunStatus  # noqa: E402
from doc_synthesis_lab.synthesis_packager import (  # noqa: E402
    RESULT_BYTE_LIMIT,
    AgentSynthesisMerger,
    DeliverableWriter,
    deep_merge_lossless,
)


def _resolve_output_targets(out_arg: str | None) -> tuple[Path, Path]:
    raw = Path(out_arg) if out_arg else Path("/app/output")
    if raw.suffix.lower() == ".json":
        return raw.parent, raw
    return raw, raw / "result.json"


def execute_pipeline(
    case_path: Path | None = None,
    input_dir: Path | None = None,
    work_dir: Path | None = None,
    output_target: str | None = None,
    agent_json: Path | None = None,
) -> dict[str, Any]:
    out_dir, result_path = _resolve_output_targets(output_target)
    out_dir.mkdir(parents=True, exist_ok=True)

    discovery = CorpusDiscovery()
    corpus = discovery.load(case_arg=case_path, input_arg=input_dir)
    anchor_index = VerbatimAnchorIndex(corpus.paragraphs)
    comparator = SixAxisComparabilityEngine()
    bundle = comparator.audit_corpus(corpus, anchor_index)

    merger = AgentSynthesisMerger(anchor_index, min_match=0.85)
    merge_info = merger.discover_and_adopt(bundle, agent_json_path=agent_json, work_dir=work_dir)

    writer = DeliverableWriter()
    result_obj, result_bytes, deliverables = writer.build_and_write(
        corpus=corpus,
        bundle=bundle,
        merge=merge_info,
        out_dir=out_dir,
        result_path=result_path,
        work_dir=work_dir,
    )

    return {
        "ok": True,
        "case_id": result_obj.get("case_id"),
        "status": result_obj.get("status"),
        "documents_indexed": len(bundle.papers),
        "manifest_total": len(bundle.manifest),
        "comparable_pairs": sum(1 for a in bundle.pair_audits if a.allow_quantitative_pooling),
        "noncomparable_pairs": sum(1 for a in bundle.pair_audits if not a.allow_quantitative_pooling),
        "pooling_decision": bundle.pooling_decision,
        "tables_extracted": len(bundle.extracted_tables),
        "custom_fields_extracted": len(bundle.custom_target_fields),
        "agent_json_adopted": merge_info.adopted,
        "verified_quotes": result_obj.get("verification", {}).get("verified_quotes", 0),
        "rejected_quotes": merge_info.rejected_quotes,
        "illegal_pooling_blocked": len(merge_info.illegal_pooling_alerts),
        "result_path": str(result_path),
        "result_bytes": result_bytes,
        "deliverables_count": len(deliverables),
    }


def run_selftest(pkg_root: Path) -> tuple[bool, dict[str, Any]]:
    checks: dict[str, bool] = {}
    notes: list[str] = []

    with tempfile.TemporaryDirectory(prefix="multidoc_selftest_") as td:
        base = Path(td)

        # 1. Normal multi-document case (package demo-case if present, else synthetic)
        demo_dir = pkg_root / "examples" / "demo-case"
        demo_case = demo_dir / "case.json"
        out_norm = base / "out_norm"
        work_norm = base / "work_norm"
        if demo_case.is_file():
            res_norm = execute_pipeline(case_path=demo_case, work_dir=work_norm, output_target=str(out_norm))
        else:
            synth_in = base / "synth_in"
            synth_in.mkdir()
            (synth_in / "case.json").write_text(
                json.dumps({
                    "case_id": "SELFTEST-01",
                    "task_instruction": "Compare study_a and study_b across 6 axes.",
                    "output_contract": {"comparison_matrix": {"type": "path"}, "comparability_audit": {"type": "path"}},
                }),
                encoding="utf-8",
            )
            (synth_in / "comparison-workorder.json").write_text(
                json.dumps({
                    "case_id": "SELFTEST-01",
                    "documents": [
                        {"source_document_id": "DOC-A", "filename": "study_a.md"},
                        {"source_document_id": "DOC-B", "filename": "study_b.md"},
                    ],
                }),
                encoding="utf-8",
            )
            (synth_in / "study_a.md").write_text(
                "# Study A\n\n0.5 g/L anatase TiO2 achieved 88.0% Methylene Blue degradation under 365 nm UV-A for 60 min (n = 3).\n",
                encoding="utf-8",
            )
            (synth_in / "study_b.md").write_text(
                "# Study B\n\nMesoporous TiO2 reached rate constant 0.031 min^-1 on Rhodamine B under 120 min visible Xe lamp; catalyst loading and replicate count were not reported.\n",
                encoding="utf-8",
            )
            res_norm = execute_pipeline(input_dir=synth_in, work_dir=work_norm, output_target=str(out_norm))

        norm_json = json.loads((out_norm / "result.json").read_text(encoding="utf-8"))
        matrix_json = json.loads((out_norm / "comparison-matrix.json").read_text(encoding="utf-8"))
        audit_json = json.loads((out_norm / "comparability-audit.json").read_text(encoding="utf-8"))
        anom_json = json.loads((out_norm / "anomaly-report.json").read_text(encoding="utf-8"))
        no_zero_unreported = all(
            cell.get("value") is None
            for row in matrix_json.get("rows", [])
            for cell in row.get("fields", {}).values()
            if cell.get("reporting_state") == "not_reported"
        )
        checks["normal_answered_not_partial"] = norm_json.get("status") == RunStatus.ANSWERED.value
        checks["normal_under_19500b"] = res_norm["result_bytes"] <= RESULT_BYTE_LIMIT
        checks["normal_noncomparable_blocked"] = res_norm["noncomparable_pairs"] >= 1
        checks["three_state_null_not_zero"] = no_zero_unreported
        checks["no_duplicate_underscore_files"] = not (out_norm / "comparison_matrix.json").exists()
        checks["companion_csv_review_and_tasks"] = (
            (out_norm / "comparison-matrix.csv").is_file()
            and (out_norm / "run-review.md").is_file()
            and (work_norm / "agent_tasks.json").is_file()
            and bool(anom_json.get("self_reported"))
            and bool(audit_json.get("pooling_inclusion_exclusion"))
        )
        path_val = norm_json.get("comparison_matrix")
        checks["path_contract_object_shape"] = (
            isinstance(path_val, dict)
            and path_val.get("type") == "path"
            and isinstance(path_val.get("value"), str)
            and (out_norm / path_val["value"]).is_file()
        )
        checks["top_level_conflict_and_noncomp"] = (
            "conflict_attribution" in norm_json and "noncomparable_conditions" in norm_json
        )

        # 2. Lossless --agent-json deep-merge, quote verification & illegal-pooling guard
        agent_file = work_norm / "agent_synthesis.json"
        first_para_quote = ""
        doc_ids_norm = [r["source_document_id"] for r in matrix_json.get("rows", [])]
        for row in matrix_json.get("rows", []):
            for cell in row.get("fields", {}).values():
                if cell.get("verbatim_quote"):
                    first_para_quote = str(cell["verbatim_quote"])
                    break
            if first_para_quote:
                break
        agent_payload = {
            "case_id": norm_json.get("case_id"),
            "summary": "Verified noncomparable pair: metrics, units and operating regimes diverge.",
            "claims": [
                {
                    "text": "Verified claim anchored to exact source quote",
                    "evidence": [{"quote": first_para_quote}],
                },
                {
                    "text": "Hallucinated quote must be flagged unverified",
                    "evidence": [{"quote": "Completely fabricated sentence absent from all papers 999.9%."}],
                },
            ],
            "synthesis_groups": [
                {"subset_label": "ILLEGAL_POOL_TRAP", "document_ids": doc_ids_norm[:2], "pool_quantitative": True}
            ],
            "contract_fields": {
                "comparison_matrix": {"agent_review_note": "Confirmed 3-state reporting integrity"}
            },
            "uncertainties": [
                {
                    "kind": "explicit_not_reported_condition",
                    "item": "agent_added_gap",
                    "detail": "Agent recorded an extra unreported parameter for post-merge count audit",
                    "resolution": "Preserved as null without zero-filling",
                }
            ],
        }
        agent_file.write_text(json.dumps(agent_payload, ensure_ascii=False), encoding="utf-8")
        out_merge = base / "out_merge"
        res_merge = execute_pipeline(
            case_path=demo_case if demo_case.is_file() else (base / "synth_in" / "case.json"),
            work_dir=work_norm,
            output_target=str(out_merge),
            agent_json=agent_file,
        )
        merge_res_obj = json.loads((out_merge / "result.json").read_text(encoding="utf-8"))
        merge_anom = json.loads((out_merge / "anomaly-report.json").read_text(encoding="utf-8"))
        merge_cards = json.loads((out_merge / "evidence-cards.json").read_text(encoding="utf-8"))
        merge_unc_list = merge_res_obj.get("uncertainties") if "uncertainties" in merge_res_obj else merge_res_obj.get("uncertainty", [])

        cards_dedup_ok = True
        for card in merge_cards.get("cards", []):
            seen_ca: set[tuple[str, str, str]] = set()
            for anc in card.get("anchors", []):
                ak = (str(anc.get("source_document_id")), str(anc.get("paragraph_id")), str(anc.get("verbatim_quote")).strip().lower())
                if ak in seen_ca:
                    cards_dedup_ok = False
                seen_ca.add(ak)

        # 3. Case-2 inline contract + list-of-dict/JSON-schema contract + semantic routing + table/target-fields audit
        c2_in = base / "c2_inline_in"
        c2_out = base / "c2_inline_out"
        c2_wk = base / "c2_inline_wk"
        c2_in.mkdir()
        c2_wk.mkdir()
        (c2_in / "case.json").write_text(
            json.dumps({
                "case_id": "C2-ORDER-TEST",
                "task_instruction": "Read material and output anchored claims, coverage, provenance_and_changes and uncertainties.",
                "output_contract": [
                    {"name": "result", "description": "Primary result"},
                    {"name": "evidence", "description": "Verbatim evidence"},
                    {"name": "status", "description": "Status enum"},
                    {"name": "case_id", "description": "Verbatim case_id"},
                    {"name": "claims", "description": "Claims with kind, source_id, location, evidence"},
                    {"name": "uncertainties", "description": "Structured uncertainties"},
                    {"name": "coverage", "description": "Read scope"},
                    {"name": "provenance_and_changes", "description": "Change log"},
                ],
            }),
            encoding="utf-8",
        )
        (c2_in / "target-fields.json").write_text(
            json.dumps([
                {"field_id": "capacity_retention", "description": "capacity retention", "unit": "%"},
                {"field_id": "mass_loading", "description": "mass loading", "unit": "mg/cm2"},
                {"field_id": "electrolyte_ph", "description": "electrolyte pH"},
            ]),
            encoding="utf-8",
        )
        (c2_in / "material.md").write_text(
            "# Demo Material\n\nThe electrode retained 92 % of its initial capacity after 500 cycles at 1 A/g.\n\n"
            "All measurements were repeated three times and the error was below 4 %.\n\n"
            "Figure 2 presents the cycling stability, and Table 1 lists the sample names. The overall mass loading was 2.5 mg/cm2.\n\n"
            "| Parameter | Value | Unit |\n"
            "|---|---|---|\n"
            "| Capacity retention | 88 | % |\n"
            "| Mass loading | 2.5 | mg/cm2 |\n",
            encoding="utf-8",
        )
        c2_agent = c2_wk / "agent_synthesis.json"
        c2_agent.write_text(
            json.dumps({
                "case_id": "C2-ORDER-TEST",
                "claims": [
                    {
                        "text": "Capacity retention reached 92% after 500 cycles at 1 A/g.",
                        "evidence": [{"paragraph_id": "P002", "quote": "The electrode retained 92 % of its initial capacity after 500 cycles at 1 A/g."}],
                    }
                ],
                "uncertainties": [
                    {
                        "kind": "not_reported",
                        "item": "active_material_chemistry",
                        "detail": "Electrode composition not stated",
                        "resolution": "Kept unreported",
                    }
                ],
            }),
            encoding="utf-8",
        )
        res_c2 = execute_pipeline(input_dir=c2_in, work_dir=c2_wk, output_target=str(c2_out), agent_json=c2_agent)
        c2_obj = json.loads((c2_out / "result.json").read_text(encoding="utf-8"))
        c2_anom = json.loads((c2_out / "anomaly-report.json").read_text(encoding="utf-8"))
        c2_cards = json.loads((c2_out / "evidence-cards.json").read_text(encoding="utf-8"))
        c2_keys = list(c2_obj.keys())
        c2_first8_ok = set(c2_keys[:8]) == {
            "case_id", "status", "result", "evidence", "claims", "uncertainties", "coverage", "provenance_and_changes"
        }
        c2_no_dup_unc = "uncertainties" in c2_obj and "uncertainty" not in c2_obj
        c2_semantic_ok = (
            isinstance(c2_obj.get("coverage"), dict)
            and "files_read" in c2_obj["coverage"]
            and isinstance(c2_obj.get("provenance_and_changes"), list)
        )
        c2_claim0 = (c2_obj.get("claims") or [{}])[0]
        c2_claim_backfilled = all(bool(c2_claim0.get(k)) for k in ("kind", "source_id", "source_document_id", "location"))
        c2_anom_match = c2_anom["counts"]["uncertainties_logged"] == len(c2_obj["uncertainties"])
        c2_card_pids = [a.get("paragraph_id") for a in (c2_cards["cards"][0]["anchors"] if c2_cards.get("cards") else [])]
        c2_card_distinct_pids = len(c2_card_pids) == len(set(c2_card_pids))
        c2_tables_and_tf = (
            res_c2["tables_extracted"] >= 1
            and res_c2["custom_fields_extracted"] == 3
            and c2_anom["counts"]["value_conflicts"] >= 1
        )

        merged_dict_ok = deep_merge_lossless({"a": {"x": 1, "y": 2}}, {"a": {"y": 9, "z": 3}}) == {"a": {"x": 1, "y": 9, "z": 3}}
        checks["agent_lossless_merge"] = bool(res_merge["agent_json_adopted"] and merged_dict_ok)
        checks["agent_quote_gate_rejects_fake"] = res_merge["rejected_quotes"] == 1 and res_merge["verified_quotes"] >= 1
        checks["illegal_pooling_guard_active"] = res_merge["illegal_pooling_blocked"] >= 1
        checks["contract_keys_first_no_dup_unc"] = c2_first8_ok and c2_no_dup_unc and c2_semantic_ok
        checks["adopted_claims_backfilled"] = c2_claim_backfilled
        checks["anomaly_counts_post_merge"] = (
            merge_anom["counts"]["uncertainties_logged"] == len(merge_unc_list) and c2_anom_match
        )
        checks["card_anchors_deduplicated"] = cards_dedup_ok and c2_card_distinct_pids
        checks["table_and_target_fields_conflict_audit"] = c2_tables_and_tf

        # 4. Stress tests: 5-doc AND 18-doc inline contracts strictly <= 19,500 B
        for doc_count in (5, 18):
            st_in = base / f"stress_{doc_count}_in"
            st_out = base / f"stress_{doc_count}_out"
            st_in.mkdir()
            docs_meta = []
            dyes = ("Methylene Blue (MB)", "Rhodamine B (RhB)", "Methyl Orange (MO)", "Congo Red (CR)", "Tetracycline (TC)")
            mats = ("anatase TiO2", "mesoporous TiO2", "g-C3N4", "ZnO", "BiOBr")
            for idx in range(doc_count):
                did = f"CORPUS-DOC-{idx + 1:02d}"
                fn = f"paper_{idx + 1:02d}.md"
                docs_meta.append({"source_document_id": did, "filename": fn})
                dye = dyes[idx % len(dyes)]
                mat = mats[idx % len(mats)]
                metric_txt = (
                    f"achieved {82.0 + (idx % 15):.1f}% degradation efficiency after {60 + (idx % 3) * 30} min"
                    if idx % 2 == 0
                    else f"reached apparent pseudo-first-order rate constant {0.015 + idx * 0.002:.3f} min^-1"
                )
                omit_txt = (
                    "dark adsorption equilibrium duration was not reported."
                    if idx % 2 == 0
                    else "catalyst loading and replicate count were not reported; 60 min percent removal was omitted."
                )
                (st_in / fn).write_text(
                    f"# Study {idx + 1}: {mat} on {dye}\n\n"
                    f"Setup: {0.5 + (idx % 4) * 0.25:.2f} g/L {mat} in {10 + idx} mg/L {dye} aqueous solution under "
                    f"{'365 nm UV-A' if idx % 2 == 0 else 'visible Xe lamp'} for {60 + (idx % 3) * 30} min"
                    f"{' (n = 3 replicates)' if idx % 2 == 0 else ''}.\n\n"
                    f"Finding: The catalyst {metric_txt}; {omit_txt}\n",
                    encoding="utf-8",
                )
            inline_oc = {
                "type": "object",
                "properties": {
                    "comparison_matrix": "Full multi-document 7-field matrix",
                    "comparability_audit": "6-axis pairwise comparability audit",
                    "evidence_cards": "Cross-document evidence cards",
                    "conflict_analysis": "Conflict attribution records",
                    "result": "Synthesis summary",
                    "claims": "Anchored claims",
                    "evidence": "Verbatim evidence spans",
                    "uncertainties": "All unreported and noncomparable boundaries",
                },
            }
            (st_in / "case.json").write_text(
                json.dumps({"case_id": f"STRESS-{doc_count}DOC", "task_instruction": "Compare all papers across 6 axes.", "output_contract": inline_oc}),
                encoding="utf-8",
            )
            (st_in / "comparison-workorder.json").write_text(
                json.dumps({"case_id": f"STRESS-{doc_count}DOC", "documents": docs_meta}),
                encoding="utf-8",
            )
            res_st = execute_pipeline(input_dir=st_in, output_target=str(st_out))
            st_obj = json.loads((st_out / "result.json").read_text(encoding="utf-8"))
            req_keys = list(inline_oc["properties"].keys())
            all_oc_present = all(k in st_obj and st_obj[k] is not None for k in req_keys)
            core_present = (
                all(k in st_obj for k in ("deliverables", "evidence", "verification"))
                and ("uncertainties" in st_obj)
                and ("uncertainty" not in st_obj)
            )
            checks[f"stress_{doc_count}doc_inline_le_19500b"] = (
                res_st["result_bytes"] <= RESULT_BYTE_LIMIT
                and st_obj.get("status") == RunStatus.ANSWERED.value
                and all_oc_present
                and core_present
            )

        # 5. Missing input path -> rc=0, status=input_error
        out_miss = base / "out_miss" / "result.json"
        res_miss = execute_pipeline(case_path=base / "nonexistent" / "case.json", output_target=str(out_miss))
        checks["missing_input_honest"] = out_miss.is_file() and res_miss["status"] == RunStatus.INPUT_ERROR.value

        # 6. Empty {} case -> rc=0, status=insufficient_evidence
        empty_dir = base / "empty_in"
        empty_dir.mkdir()
        (empty_dir / "case.json").write_text("{}\n", encoding="utf-8")
        out_empty = base / "out_empty" / "result.json"
        res_empty = execute_pipeline(case_path=empty_dir / "case.json", output_target=str(out_empty))
        checks["empty_input_honest"] = out_empty.is_file() and res_empty["status"] == RunStatus.INSUFFICIENT_EVIDENCE.value

        # 7. Single-doc multi-doc-required refusal check
        one_dir = base / "one_doc"
        one_dir.mkdir()
        (one_dir / "case.json").write_text(
            json.dumps({"case_id": "SINGLE-01", "task_instruction": "Compare multiple research papers on TiO2."}),
            encoding="utf-8",
        )
        (one_dir / "only_one.md").write_text("# Lone Paper\n\nTiO2 achieved 80% removal.\n", encoding="utf-8")
        out_one = base / "out_one" / "result.json"
        res_one = execute_pipeline(case_path=one_dir / "case.json", output_target=str(out_one))
        checks["single_doc_refuses_multidoc_pass"] = res_one["status"] == RunStatus.INSUFFICIENT_EVIDENCE.value

        # 8. Unreadable/corrupt PDF -> honest insufficient_evidence (rc=0)
        pdf_dir = base / "bad_pdf_in"
        pdf_dir.mkdir()
        (pdf_dir / "case.json").write_text(json.dumps({"case_id": "SCAN-PDF-01", "output_contract": {"result": "string"}}), encoding="utf-8")
        (pdf_dir / "scanned_no_text.pdf").write_bytes(b"%PDF-1.4\n%binary_scan_without_text_layer\n%%EOF\n")
        out_pdf = base / "bad_pdf_out" / "result.json"
        res_pdf = execute_pipeline(case_path=pdf_dir / "case.json", output_target=str(out_pdf))
        checks["scanned_pdf_honest_insufficient"] = out_pdf.is_file() and res_pdf["status"] == RunStatus.INSUFFICIENT_EVIDENCE.value

    all_ok = all(checks.values())
    if not all_ok:
        notes.append("failed=" + ",".join(k for k, v in checks.items() if not v))
    return all_ok, {"selftest_ok": all_ok, "checks": checks, "notes": notes}


def _emit_bounded_stdout(payload: dict[str, Any], limit: int = 1900) -> None:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(text.encode("utf-8")) > limit:
        compact = {
            "ok": payload.get("ok", payload.get("selftest_ok")),
            "case_id": payload.get("case_id"),
            "status": payload.get("status"),
            "result_bytes": payload.get("result_bytes"),
        }
        text = json.dumps(compact, ensure_ascii=False, separators=(",", ":"))
    print(text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Multi-document comparison & 6-axis comparability runner")
    parser.add_argument("--case", type=Path, default=None, help="Path to case.json (or case directory)")
    parser.add_argument("--input", type=Path, default=None, help="Input directory containing case.json and corpus")
    parser.add_argument("--work", type=Path, default=None, help="Working directory for stage_brief.md, agent_tasks.json and agent JSON")
    parser.add_argument("--out", "--output", dest="output", default=None, help="Output directory or result.json path")
    parser.add_argument("--agent-json", type=Path, default=None, help="Optional agent synthesis/judgement JSON to merge")
    parser.add_argument("--selftest", action="store_true", help="Run built-in multi-scenario offline verification")
    args = parser.parse_args(argv)

    if args.selftest:
        ok, report = run_selftest(SCRIPT_DIR.parent)
        _emit_bounded_stdout(report)
        return 0 if ok else 1

    try:
        summary = execute_pipeline(
            case_path=args.case,
            input_dir=args.input,
            work_dir=args.work,
            output_target=args.output,
            agent_json=args.agent_json,
        )
        _emit_bounded_stdout(summary)
        return 0
    except Exception as exc:
        out_dir, result_path = _resolve_output_targets(args.output)
        out_dir.mkdir(parents=True, exist_ok=True)
        fallback = {
            "case_id": "unknown-case",
            "status": RunStatus.INPUT_ERROR.value,
            "status_reason": f"pipeline exception: {type(exc).__name__}: {exc}",
            "evidence": [],
            "uncertainty": [
                {
                    "kind": "runtime_exception",
                    "item": "run_skill_safe",
                    "detail": f"{type(exc).__name__}: {exc}",
                    "resolution": "Emitted honest fallback result.json with exit code 0",
                }
            ],
        }
        result_path.write_text(json.dumps(fallback, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        _emit_bounded_stdout({"ok": False, "status": RunStatus.INPUT_ERROR.value, "error": type(exc).__name__})
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
