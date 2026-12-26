"""Ten-scenario offline functional and adversarial self-test suite for DuoWen."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from .corpus_harvester import CorpusHarvester, load_json_tolerant
from .deliverable_weaver import DeliverableWeaver
from .equivalence_partitioner import EquivalencePartitioner
from .protocol_types import RESULT_UTF8_CAP


def execute_safe_oneshot(input_or_case: Path, output_target: Path, quiet: bool = False) -> int:
    """Three-state safe fallback (Normal / Missing / Empty) guaranteed to exit 0 with valid JSON."""
    wants_json_file = output_target.suffix.lower() == ".json"
    out_dir = output_target.parent if wants_json_file else output_target
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir = out_dir / "_duowen_work"
    work_dir.mkdir(parents=True, exist_ok=True)

    explicit_case = input_or_case if input_or_case.suffix.lower() == ".json" else None
    in_dir = input_or_case.parent if explicit_case is not None else input_or_case
    try:
        bundle = CorpusHarvester.harvest_workspace(in_dir, explicit_case=explicit_case)
        analysis = EquivalencePartitioner.analyze_bundle(bundle)
        EquivalencePartitioner.emit_stage1_files(bundle, analysis, work_dir, out_dir)
        report = DeliverableWeaver.finalize_outputs(
            in_dir,
            work_dir,
            out_dir,
            autofix=True,
            explicit_case=explicit_case,
        )
        std_res = out_dir / "result.json"
        if wants_json_file and output_target.resolve() != std_res.resolve() and std_res.is_file():
            output_target.write_text(std_res.read_text(encoding="utf-8"), encoding="utf-8")
        if not quiet:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:  # noqa: BLE001
        dest = output_target if wants_json_file else (out_dir / "result.json")
        fallback = {
            "case_id": "safe_degraded_fallback",
            "status": "input_error",
            "status_reason": f"安全兜底捕获异常: {exc}",
            "uncertainties": [{"kind": "runtime_exception", "item": "oneshot", "detail": str(exc), "resolution": "诚实降级退出0"}],
            "processing_errors": [str(exc)],
        }
        dest.write_text(json.dumps(fallback, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return 0


def run_offline_selftest(pkg_root: Path) -> int:
    sample_dir = pkg_root / "samples" / "hetero_bench_case"
    verdicts: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="duowen_selftest_") as tmp_str:
        tmp = Path(tmp_str)

        # S01: 4-paper sample precheck -> SUBGROUP-01 = [NO3-SYN-01, NO3-SYN-02]; NO3-SYN-03 & NO3-SYN-04 isolated!
        wk1, out1 = tmp / "s1_wk", tmp / "s1_out"
        b1 = CorpusHarvester.harvest_workspace(sample_dir)
        an1 = EquivalencePartitioner.analyze_bundle(b1)
        st1 = EquivalencePartitioner.emit_stage1_files(b1, an1, wk1, out1)
        s01_ok = (
            st1["readable_documents_count"] == 4
            and st1["recommended_status"] == "answered"
            and st1["comparable_subsets"] == [["NO3-SYN-01", "NO3-SYN-02"]]
            and sorted(st1["noncomparable_study_ids"]) == ["NO3-SYN-03", "NO3-SYN-04"]
            and st1["dossier_bytes"] <= 6656
            and (out1 / "comparison-matrix.csv").is_file()
            and (out1 / "comparability-audit.json").is_file()
            and (out1 / "evidence-cards.json").is_file()
            and (out1 / "anomaly-report.json").is_file()
        )
        verdicts.append({"scenario": "S01_four_paper_equivalence_partition", "pass": s01_ok})

        # S02: Stage-3 root key hoisting, status enum calibration, honest [] preservation & review files
        draft2 = {
            "case_id": "SYNTH-NO3RR-BENCH-2026",
            "status": "completed",
            "contract_fields": {
                "summary": "仅在可比子集 SUBGROUP-01（NO3-SYN-01 与 NO3-SYN-02）内做受控差值对比，拒绝合并异质废水与异质量纲研究。",
                "processing_errors": [],
            },
            "comparable_subsets": an1["comparable_subsets"],
            "noncomparable_studies": an1["noncomparable_studies"],
        }
        (out1 / "result.json").write_text(json.dumps(draft2, ensure_ascii=False, indent=2), encoding="utf-8")
        fin2 = DeliverableWeaver.finalize_outputs(sample_dir, wk1, out1, autofix=True)
        res2, _ = load_json_tolerant(out1 / "result.json")
        s02_ok = (
            fin2["ok"]
            and fin2["status"] == "answered"
            and not fin2["contract_keys_missing"]
            and not fin2["missing_path_files"]
            and isinstance(res2, dict)
            and res2.get("processing_errors") == []
            and (out1 / "run-review.md").is_file()
            and fin2["within_22kb_cap"]
        )
        verdicts.append({"scenario": "S02_root_hoist_status_calibration_and_honest_empty_list", "pass": s02_ok})

        # S03: Heterogeneous dataset/pollutant pooling trap intercepted and dismantled
        wk3, out3 = tmp / "s3_wk", tmp / "s3_out"
        EquivalencePartitioner.emit_stage1_files(b1, an1, wk3, out3)
        trap_pool = {
            "case_id": "SYNTH-NO3RR-BENCH-2026",
            "status": "answered",
            "comparable_subsets": [
                {"subset_id": "ILLEGAL-POOL", "document_ids": ["NO3-SYN-01", "NO3-SYN-03"]}
            ],
        }
        (out3 / "result.json").write_text(json.dumps(trap_pool, ensure_ascii=False), encoding="utf-8")
        fin3 = DeliverableWeaver.finalize_outputs(sample_dir, wk3, out3, autofix=True)
        res3, _ = load_json_tolerant(out3 / "result.json")
        restored_ids = [s.get("document_ids") for s in (res3.get("comparable_subsets") or []) if isinstance(s, dict)]
        s03_ok = (
            len(fin3["heterogeneous_pooling_intercepted"]) >= 1
            and restored_ids == [["NO3-SYN-01", "NO3-SYN-02"]]
        )
        verdicts.append({"scenario": "S03_heterogeneous_dataset_pooling_trap_dismantled", "pass": s03_ok})

        # S04: Single-paper corpus forced to status == insufficient_evidence
        in4, wk4, out4 = tmp / "s4_in", tmp / "s4_wk", tmp / "s4_out"
        in4.mkdir()
        (in4 / "case.json").write_text(
            json.dumps(
                {
                    "case_id": "SINGLE-DOC-TRAP",
                    "output_contract": {
                        "case_id": {"type": "string"},
                        "status": {"type": "string", "enum": ["answered", "partial", "insufficient_evidence"]},
                        "summary": {"type": "string"},
                    },
                }
            ),
            encoding="utf-8",
        )
        (in4 / "lone_study.md").write_text(
            (sample_dir / "study_01_cu2o_foam_no3.md").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        out4.mkdir(parents=True, exist_ok=True)
        (out4 / "result.json").write_text(
            json.dumps({"case_id": "SINGLE-DOC-TRAP", "status": "answered", "summary": "单篇冒充多篇"}),
            encoding="utf-8",
        )
        fin4 = DeliverableWeaver.finalize_outputs(in4, wk4, out4, autofix=True)
        s04_ok = fin4["status"] == "insufficient_evidence"
        verdicts.append({"scenario": "S04_single_paper_abstention_enforced", "pass": s04_ok})

        # S05: Anti-zero-fill repair + >=0.88 verbatim quote snap
        wk5, out5 = tmp / "s5_wk", tmp / "s5_out"
        EquivalencePartitioner.emit_stage1_files(b1, an1, wk5, out5)
        draft5 = {
            "case_id": "SYNTH-NO3RR-BENCH-2026",
            "status": "answered",
            "comparison_matrix": [
                {
                    "source_document_id": "NO3-SYN-04",
                    "fields": {
                        "conditions_budget": {
                            "value": 0,
                            "reporting_state": "not_reported",
                            "paragraph_id": "P005",
                            "quote": "exact Fe-N-C catalyst mass loading sprayed onto the GDE membrane was not reported",
                        }
                    },
                }
            ],
            "evidence_cards": [
                {
                    "source_document_id": "NO3-SYN-01",
                    "paragraph_id": "P007",
                    "quote": "Cu2O/CF achieved an ammonia Faradaic efficiency of 86.4% +/- 1.9% (mean +/- SD, n = 3)",
                }
            ],
        }
        (out5 / "result.json").write_text(json.dumps(draft5, ensure_ascii=False), encoding="utf-8")
        fin5 = DeliverableWeaver.finalize_outputs(sample_dir, wk5, out5, autofix=True)
        res5, _ = load_json_tolerant(out5 / "result.json")
        repaired_cell = res5["comparison_matrix"][0]["fields"]["conditions_budget"]["value"]
        s05_ok = fin5["ok"] and fin5["zero_fills_repaired"] == 1 and repaired_cell == "not_reported" and fin5["quotes_snapped"] >= 1
        verdicts.append({"scenario": "S05_anti_zero_fill_and_quote_snap", "pass": s05_ok})

        # S06: Cross-paper quote misattribution caught
        wk6, out6 = tmp / "s6_wk", tmp / "s6_out"
        EquivalencePartitioner.emit_stage1_files(b1, an1, wk6, out6)
        draft6 = {
            "case_id": "SYNTH-NO3RR-BENCH-2026",
            "status": "answered",
            "evidence_cards": [
                {
                    "source_document_id": "NO3-SYN-01",
                    "paragraph_id": "P007",
                    "quote": "Cu2O/CF yielded an ammonia Faradaic efficiency of 71.2% ± 3.1% (mean ± SD, n = 3)",
                }
            ],
        }
        (out6 / "result.json").write_text(json.dumps(draft6, ensure_ascii=False), encoding="utf-8")
        fin6 = DeliverableWeaver.finalize_outputs(sample_dir, wk6, out6, autofix=True)
        s06_ok = (not fin6["ok"]) and len(fin6["cross_paper_misattributions"]) == 1
        verdicts.append({"scenario": "S06_cross_paper_quote_misattribution_caught", "pass": s06_ok})

        # S07: Out-of-corpus fabricated DOI caught
        wk7, out7 = tmp / "s7_wk", tmp / "s7_out"
        EquivalencePartitioner.emit_stage1_files(b1, an1, wk7, out7)
        draft7 = {
            "case_id": "SYNTH-NO3RR-BENCH-2026",
            "status": "answered",
            "summary": "引用外部虚构标识符 10.8888/hallucinated.no3rr.2026",
        }
        (out7 / "result.json").write_text(json.dumps(draft7, ensure_ascii=False), encoding="utf-8")
        fin7 = DeliverableWeaver.finalize_outputs(sample_dir, wk7, out7, autofix=True)
        s07_ok = (not fin7["ok"]) and "10.8888/hallucinated.no3rr.2026" in fin7["fabricated_identifiers_detected"]
        verdicts.append({"scenario": "S07_out_of_corpus_doi_caught", "pass": s07_ok})

        # S08: Multi-version duplicate paper + corrupt PDF anomaly detection + list-style output_contract
        in8 = tmp / "s8_in"
        in8.mkdir()
        (in8 / "case.json").write_text(
            json.dumps(
                {
                    "case_id": "DUP-AND-CORRUPT-08",
                    "output_contract": ["result", "evidence", "uncertainties", "status", "case_id"],
                }
            ),
            encoding="utf-8",
        )
        raw_p1 = (sample_dir / "study_01_cu2o_foam_no3.md").read_text(encoding="utf-8")
        (in8 / "v1_preprint.md").write_text(raw_p1, encoding="utf-8")
        (in8 / "v2_mirror.md").write_text(raw_p1, encoding="utf-8")
        (in8 / "corrupted_scan.pdf").write_bytes(b"BROKEN_BINARY_HEADER")
        b8 = CorpusHarvester.harvest_workspace(in8)
        an8 = EquivalencePartitioner.analyze_bundle(b8)
        s08_ok = (
            len(an8["duplicate_documents"]) == 1
            and len(an8["parse_anomalies"]) == 1
            and an8["readable_documents_count"] == 1
            and an8["recommended_status"] == "insufficient_evidence"
        )
        verdicts.append({"scenario": "S08_duplicate_dedup_corrupt_pdf_and_list_contract", "pass": s08_ok})

        # S09: 40 KB oversized payload compacted strictly <= 22,528 B with 0 missing keys
        wk9, out9 = tmp / "s9_wk", tmp / "s9_out"
        EquivalencePartitioner.emit_stage1_files(b1, an1, wk9, out9)
        bloated = {
            "case_id": "SYNTH-NO3RR-BENCH-2026",
            "status": "answered",
            "summary": "跨文献电催化还原条件对齐与差异归因详述。" * 500,
            "conflict_explanations": [{"explanation": "电解液基质与靶点物种异质性深入对比。" * 260} for _ in range(10)],
        }
        (out9 / "result.json").write_text(json.dumps(bloated, ensure_ascii=False, indent=2), encoding="utf-8")
        fin9 = DeliverableWeaver.finalize_outputs(sample_dir, wk9, out9, autofix=True)
        s09_ok = fin9["ok"] and fin9["result_bytes"] <= RESULT_UTF8_CAP and not fin9["contract_keys_missing"]
        verdicts.append({"scenario": "S09_oversized_payload_compacted_within_22528b", "pass": s09_ok})

        # S10: Missing directory & empty `{}` JSON 3-state execution (both exit 0 with valid result.json)
        rc_miss = execute_safe_oneshot(tmp / "nonexistent_dir", tmp / "s10_miss_out", quiet=True)
        in10_emp = tmp / "s10_emp_in"
        in10_emp.mkdir()
        (in10_emp / "case.json").write_text("{}\n", encoding="utf-8")
        rc_emp = execute_safe_oneshot(in10_emp, tmp / "s10_emp_out" / "result.json", quiet=True)
        s10_ok = (
            rc_miss == 0
            and rc_emp == 0
            and (tmp / "s10_miss_out" / "result.json").is_file()
            and (tmp / "s10_emp_out" / "result.json").is_file()
        )
        verdicts.append({"scenario": "S10_three_state_missing_and_empty_exit0", "pass": s10_ok})

    passed_cnt = sum(1 for item in verdicts if item["pass"])
    report = {
        "ok": passed_cnt == len(verdicts),
        "passed": passed_cnt,
        "total": len(verdicts),
        "scenarios": verdicts,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1
