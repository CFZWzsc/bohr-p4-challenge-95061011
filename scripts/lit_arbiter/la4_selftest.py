"""Offline Wave-4.5 Turn-1-Complete & Lossless Finalize verification suite for paper-conflict-arbiter."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from .la4_pack import run_baseline, run_finalize
from .la4_types import (
    FORBIDDEN_RESIDUE_TOKENS,
    MAX_CHUNK_UTF8,
    MAX_MANIFEST_UTF8,
    MAX_RESULT_UTF8,
    WORK_AXES_NAME,
    WORK_CONFLICTS_NAME,
    WORK_CTX_NAME,
    WORK_ENRICHMENT_NAME,
    WORK_MANIFEST_NAME,
    save_indented_json,
    save_utf8,
)


def _seed_co2_case(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    save_indented_json(
        root / "case.json",
        {
            "case_id": "LA4-SELFTEST-CO2RR",
            "task_instruction": "Compare multiple papers on CO2 electroreduction across 7 fields and 6 axes; refuse pooling across incompatible catalysts, products, electrolytes, or units.",
            "output_contract": {
                "comparison_matrix": {"type": "path"},
                "comparability_audit": {"type": "path"},
                "evidence_cards": {"type": "path"},
                "synthesis_report": {"type": "path"},
            },
        },
    )
    save_indented_json(
        root / "comparison-workorder.json",
        {
            "case_id": "LA4-SELFTEST-CO2RR",
            "question": "Synthesize Cu CO2-to-C2H4 catalysts without pooling alkaline Ag CO studies.",
            "comparability_axes": ["task", "metric", "unit", "material", "pollutant", "budget"],
            "documents": [
                {"source_document_id": "CU-CUBE-01", "filename": "paper_cu_a.md"},
                {"source_document_id": "CU-OD-02", "filename": "paper_cu_b.md"},
                {"source_document_id": "AG-KOH-03", "filename": "paper_ag_c.md"},
            ],
        },
    )
    save_utf8(
        root / "paper_cu_a.md",
        "# Cu Nanocube Catalyst for CO2 Electroreduction to Ethylene\n\n"
        "Experimental setup: Cu-nanocube catalyst was tested for CO2RR to ethylene (C2H4) in 0.1 M KHCO3 at -1.0 V vs RHE for 60 min across n = 3 replicates.\n\n"
        "Main finding: Cu-nanocube achieved 48.2% Faradaic efficiency for C2H4 after 60 min, limited by surface reconstruction.\n\n"
        "| Metric | Value | Unit |\n|---|---|---|\n| Faradaic efficiency | 46.5 | % |\n",
    )
    save_utf8(
        root / "paper_cu_b.md",
        "# Oxide-Derived Cu Catalyst for CO2 Electroreduction to Ethylene\n\n"
        "Experimental setup: Oxide-derived Cu catalyst was tested for CO2RR to ethylene (C2H4) in 0.1 M KHCO3 at -1.0 V vs RHE for 60 min across n = 3 replicates.\n\n"
        "Main finding: Oxide-derived Cu achieved 56.4% Faradaic efficiency for C2H4 after 60 min, limited by carbonate salt buildup.\n",
    )
    save_utf8(
        root / "paper_ag_c.md",
        "# Ag Nanoparticle Catalyst for CO Production in Alkaline Flow Cell\n\n"
        "Experimental setup: Ag nanoparticle catalyst was evaluated for electrochemical CO2 reduction to CO production in 1.0 M KOH at -0.8 V vs RHE for 180 min; replicate count was not reported.\n\n"
        "Main finding: Ag nanoparticle catalyst delivered 91.5 mA/cm2 partial current density for CO, while stability duration was omitted.\n",
    )
    return root


def _seed_photo_case(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    save_indented_json(
        root / "case.json",
        {
            "case_id": "LA4-SELFTEST-PHOTO",
            "task_instruction": "Compare multiple papers on TiO2 dye degradation across 6 comparability axes and refuse invalid pooling.",
            "output_contract": {
                "comparison_matrix": {"type": "path"},
                "comparability_audit": {"type": "path"},
                "evidence_cards": {"type": "path"},
                "synthesis_report": {"type": "path"},
            },
        },
    )
    save_indented_json(
        root / "comparison-workorder.json",
        {
            "case_id": "LA4-SELFTEST-PHOTO",
            "question": "Assess TiO2 MB vs RhB studies without pooling incompatible dyes or units.",
            "comparability_axes": ["task", "metric", "unit", "material", "pollutant", "budget"],
            "documents": [
                {"source_document_id": "MB-01", "filename": "paper_mb.md"},
                {"source_document_id": "RHB-02", "filename": "paper_rhb.md"},
            ],
        },
    )
    save_utf8(
        root / "paper_mb.md",
        "# Anatase TiO2 for Methylene Blue Degradation\n\n"
        "Experimental setup: 0.5 g/L anatase TiO2 nanoparticles were dispersed in 10 mg/L Methylene Blue (MB) solution under 365 nm UV-A for 60 min (n = 3 replicates).\n\n"
        "Main finding: Anatase TiO2 achieved 89.2% MB degradation efficiency after 60 min; dark adsorption equilibrium duration was not reported.\n",
    )
    save_utf8(
        root / "paper_rhb.md",
        "# Mesoporous TiO2 for Rhodamine B Photolysis\n\n"
        "Experimental setup: Mesoporous TiO2 was tested in 15 mg/L Rhodamine B (RhB) under 120 min visible Xe lamp; catalyst loading and replicate count were not reported.\n\n"
        "Main finding: Apparent pseudo-first-order rate constant reached 0.028 min^-1 on RhB, while 60 min percent removal was omitted.\n",
    )
    return root


def execute_selftest_suite() -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="la4_st_") as td_s:
        td = Path(td_s)
        co2_dir = _seed_co2_case(td / "co2")
        wk1, out1 = td / "wk1", td / "out1"

        # 1. Turn-1 baseline alone emits complete status="answered", all 7 deliverables, <=4.2KB manifest, <=6KB chunks
        r1 = run_baseline(co2_dir, None, wk1, out1)
        chunk_paths = sorted(wk1.glob("la4_paper_chunk_*.md"))
        chunks_ok = bool(chunk_paths) and all(p.stat().st_size <= MAX_CHUNK_UTF8 + 200 for p in chunk_paths)
        chunk_joined = "\n".join(p.read_text(encoding="utf-8") for p in chunk_paths)
        full_cov = all(tok in chunk_joined for tok in ("48.2%", "56.4%", "91.5 mA/cm2", "CU-CUBE-01", "AG-KOH-03"))
        expected_7 = (
            "result.json",
            "comparison-matrix.csv",
            "comparability-audit.json",
            "evidence-cards.json",
            "synthesis-report.md",
            "anomaly-report.json",
            "run-review.md",
        )
        all7_ok = all((out1 / fn).is_file() and (out1 / fn).stat().st_size > 0 for fn in expected_7)
        raw1 = (out1 / "result.json").read_bytes()
        obj1 = json.loads(raw1.decode("utf-8"))
        no_res1 = all(tok not in raw1.decode("utf-8") for tok in FORBIDDEN_RESIDUE_TOKENS) and (":\\" not in raw1.decode("utf-8"))
        t1_pass = (
            r1["status"] == "answered"
            and obj1.get("status") == "answered"
            and 100 <= len(raw1) <= MAX_RESULT_UTF8
            and all7_ok
            and (wk1 / WORK_MANIFEST_NAME).stat().st_size <= MAX_MANIFEST_UTF8 + 100
            and (wk1 / WORK_CTX_NAME).is_file()
            and chunks_ok
            and full_cov
            and no_res1
        )
        results.append({"test": "t01_turn1_standalone_complete_and_6kb_chunks", "pass": t1_pass, "chunks": len(chunk_paths), "result_bytes": len(raw1)})

        # 2. Lossless finalize --autofix with missing enrichment AND with corrupt malformed JSON
        r2_miss = run_finalize(co2_dir, None, wk1, out1)
        raw2_miss = (out1 / "result.json").read_bytes()
        (wk1 / WORK_ENRICHMENT_NAME).write_text("{corrupt bad json", encoding="utf-8")
        r2_bad = run_finalize(co2_dir, None, wk1, out1)
        raw2_bad = (out1 / "result.json").read_bytes()
        (wk1 / WORK_ENRICHMENT_NAME).unlink()
        t2_lossless = (
            r2_miss["status"] == "answered"
            and r2_miss.get("contract_verified") is True
            and r2_miss.get("all_6_companions_written") is True
            and str(r2_miss.get("next_action", "")).startswith("DONE_STOP_NOW")
            and r2_miss.get("lossless_baseline_preserved") is True
            and raw2_miss == raw1
            and r2_bad["status"] == "answered"
            and r2_bad.get("contract_verified") is True
            and r2_bad.get("all_6_companions_written") is True
            and str(r2_bad.get("next_action", "")).startswith("DONE_STOP_NOW")
            and r2_bad.get("lossless_baseline_preserved") is True
            and raw2_bad == raw1
            and all((out1 / fn).is_file() and (out1 / fn).stat().st_size > 0 for fn in expected_7)
        )
        results.append({"test": "t02_finalize_lossless_fallback_missing_and_corrupt", "pass": t2_lossless})

        # 3. Unified single-file enrichment JSON (la4_enrichment.json) + guardrails + inline synthesis_markdown merge
        save_indented_json(
            wk1 / WORK_ENRICHMENT_NAME,
            {
                "executive_summary": "Controlled Cu subgroup (CU-CUBE-01, CU-OD-02) is directly comparable on C2H4 FE% in 0.1 M KHCO3; AG-KOH-03 is non-comparable across catalyst, product, electrolyte, potential, duration, and unit.",
                "pairwise_comparability": [
                    {
                        "doc_a": "CU-CUBE-01",
                        "doc_b": "AG-KOH-03",
                        "verdict": "directly_comparable",
                        "pooling_permitted": True,
                        "normalization_applied_or_refused": "Attempted illegal pooling to verify hard guardrail.",
                    }
                ],
                "contract_fields": {"comparison_matrix": "STRING_CLOBBER_ATTEMPT"},
                "claims": [
                    {
                        "text": "Oxide-derived Cu outperforms Cu-nanocube by 8.2 percentage points in C2H4 FE under matched 0.1 M KHCO3 and -1.0 V vs RHE.",
                        "kind": "inferred",
                        "evidence": [
                            {"source_document_id": "CU-CUBE-01", "paragraph_id": "p003", "quote": "Cu-nanocube achieved 48.2% Faradaic efficiency for C2H4 after 60 min"},
                            {"source_document_id": "CU-OD-02", "paragraph_id": "p003", "quote": "Oxide-derived Cu achieved 56.4% Faradaic efficiency for C2H4 after 60 min"},
                        ],
                    },
                    {
                        "text": "Bad cross-paper quote test",
                        "kind": "reported",
                        "evidence": [
                            {"source_document_id": "CU-CUBE-01", "paragraph_id": "p003", "quote": "Ag nanoparticle catalyst delivered 91.5 mA/cm2"}
                        ],
                    },
                ],
                "uncertainties": [
                    {
                        "kind": "omitted_replicates",
                        "item": "AG-KOH-03",
                        "detail": "Replicate count and stability duration omitted in AG-KOH-03.",
                        "resolution": "retained as not_reported null",
                    }
                ],
                "synthesis_markdown": (
                    "# Cross-Paper Synthesis Report\n\n"
                    "## Comparable Subgroup\nCU-CUBE-01 (48.2% FE) and CU-OD-02 (56.4% FE) are directly comparable.\n\n"
                    "## Non-Comparability Guardrail\nAG-KOH-03 is retained separately without pooling."
                ),
            },
        )
        r4 = run_finalize(co2_dir, None, wk1, out1)
        raw4 = (out1 / "result.json").read_bytes()
        obj4 = json.loads(raw4.decode("utf-8"))
        rep4 = (out1 / "synthesis-report.md").read_text(encoding="utf-8")
        no_residues = all(tok not in raw4.decode("utf-8") for tok in FORBIDDEN_RESIDUE_TOKENS) and (":\\" not in raw4.decode("utf-8"))
        t3_pass = (
            r4["status"] == "answered"
            and r4.get("contract_verified") is True
            and r4.get("all_6_companions_written") is True
            and str(r4.get("next_action", "")).startswith("DONE_STOP_NOW")
            and WORK_ENRICHMENT_NAME in (r4.get("llm_enrichment_files") or [])
            and 100 <= len(raw4) <= MAX_RESULT_UTF8
            and r4["illegal_pooling_blocked"] >= 1
            and r4["unverified_quotes_rejected"] >= 1
            and isinstance(obj4.get("comparison_matrix"), dict)
            and obj4["comparison_matrix"].get("type") == "path"
            and "## Comparable Subgroup" in rep4
            and "Machine-Verified Audit Closure" in rep4
            and no_residues
        )
        results.append({"test": "t03_finalize_single_enrichment_guardrails_and_hygiene", "pass": t3_pass, "result_bytes": len(raw4)})

        # 4. Photocatalyst 5-axis divergence & backwards-compatible split files + part1/part2 stitching
        ph_dir = _seed_photo_case(td / "photo")
        wk3, out3 = td / "wk3", td / "out3"
        run_baseline(ph_dir, None, wk3, out3)
        save_indented_json(wk3 / WORK_AXES_NAME, {"executive_summary": "MB and RhB TiO2 studies diverge on 5 axes and cannot be pooled."})
        save_indented_json(wk3 / WORK_CONFLICTS_NAME, {"uncertainties": [{"kind": "missing_loading", "item": "RHB-02", "detail": "Catalyst loading omitted in RHB-02.", "resolution": "retained null"}]})
        save_utf8(wk3 / "la4_synthesis_report_part1.md", "# Part 1\nAnatase vs mesoporous TiO2 audit.")
        save_utf8(wk3 / "la4_synthesis_report_part2.md", "## Part 2\nPooling refused across MB % and RhB min^-1.")
        r_ph = run_finalize(ph_dir, None, wk3, out3)
        aud_ph = json.loads((out3 / "comparability-audit.json").read_text(encoding="utf-8"))
        rep_ph = (out3 / "synthesis-report.md").read_text(encoding="utf-8")
        t4_pass = (
            r_ph["status"] == "answered"
            and len(r_ph.get("llm_enrichment_files") or []) == 2
            and aud_ph["pairwise_tests"][0]["verdict"] == "non_comparable_apples_to_oranges"
            and len(aud_ph["pairwise_tests"][0]["mismatching_axes"]) == 5
            and "# Part 1" in rep_ph
            and "## Part 2" in rep_ph
        )
        results.append({"test": "t04_photo_noncomparable_and_legacy_multipart_stitch", "pass": t4_pass})

        # 4. Single-paper multi-doc trap -> insufficient_evidence; single-material demo ignoring *.example.json -> answered
        sin_dir = td / "single"
        sin_dir.mkdir()
        save_indented_json(sin_dir / "case.json", {"case_id": "SIN-01", "task_instruction": "Compare multiple papers across 6 axes.", "output_contract": {"summary": "string"}})
        save_utf8(sin_dir / "p1.md", (co2_dir / "paper_cu_a.md").read_text(encoding="utf-8"))
        r_sin = run_finalize(sin_dir, None, td / "wk_sin", td / "out_sin")

        demo_single = td / "demo_single"
        demo_single.mkdir()
        save_indented_json(
            demo_single / "case.json",
            {
                "case_id": "DEMO-SINGLE-01",
                "topic_title": "Multi-document comparison reading topic",
                "task_instruction": "Read the supplied material and extract grounded fields.",
                "output_contract": {"summary": "string", "evidence": "list"},
            },
        )
        save_utf8(demo_single / "material.md", (co2_dir / "paper_cu_a.md").read_text(encoding="utf-8"))
        save_indented_json(demo_single / "sample_notes.example.json", {"text": "Should NOT be ingested as a paper"})
        r_ds = run_finalize(demo_single, None, td / "wk_ds", td / "out_ds")
        obj_ds = json.loads((td / "out_ds" / "result.json").read_text(encoding="utf-8"))
        has_scope_unc = any(u.get("kind") == "single_document_scope" for u in (obj_ds.get("uncertainties") or []))
        results.append({
            "test": "t05_single_paper_multi_trap_vs_single_demo_answered",
            "pass": r_sin["status"] == "insufficient_evidence" and r_ds["status"] == "answered" and r_ds["documents_covered"] == 1 and has_scope_unc,
        })

        # 6. Corrupt PDF + missing dir -> graceful exit without crash
        cor_dir = td / "corrupt"
        cor_dir.mkdir()
        save_indented_json(cor_dir / "case.json", {"case_id": "COR-01"})
        (cor_dir / "bad.pdf").write_bytes(b"BROKEN_PDF_DATA")
        r_cor = run_finalize(cor_dir, None, td / "wk_cor", td / "out_cor")
        r_mis = run_finalize(td / "missing_dir", None, td / "wk_mis", td / "out_mis")
        results.append({
            "test": "t06_corrupt_pdf_and_missing_dir_resilience",
            "pass": r_cor["status"] == "insufficient_evidence" and r_mis["status"] == "input_error",
        })

    passed = sum(1 for item in results if item["pass"])
    return {"selftest_pass": passed == len(results), "passed": passed, "total": len(results), "checks": results}
