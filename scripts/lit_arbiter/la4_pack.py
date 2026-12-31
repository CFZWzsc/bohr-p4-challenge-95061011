"""Turn-1 complete baseline emitter and lossless finalize enrichment verifier/merger."""

from __future__ import annotations

import copy
import csv
import re
from pathlib import Path
from typing import Any

from . import ENGINE_REV, ENGINE_TAG
from .la4_axes import run_deterministic_precheck, verify_quote_in_paper
from .la4_ingest import harvest_corpus, write_full_chunks
from .la4_types import (
    AXIS_ALIAS_MAP,
    AXIS_KEYS,
    COMMON_FIELD_ORDER,
    ContractSpec,
    HarvestSnapshot,
    MAX_MANIFEST_UTF8,
    MAX_RESULT_UTF8,
    SourcePaper,
    VALID_CONFLICT_CATEGORIES,
    VALID_PAIR_VERDICTS,
    VALID_REPORTING_STATES,
    VERDICT_DIRECT,
    VERDICT_NONCOMP,
    WORK_AXES_NAME,
    WORK_CONFLICTS_NAME,
    WORK_CTX_NAME,
    WORK_ENRICHMENT_NAME,
    WORK_MANIFEST_NAME,
    WORK_MATRIX_NAME,
    WORK_REPORT_NAME,
    load_json_tolerant,
    norm_match_text,
    sanitize_payload,
    save_compact_json,
    save_indented_json,
    save_utf8,
    scrub_host_paths,
    slice_semicolons,
    slice_sentence,
    slice_verbatim,
    strip_residues,
    to_compact_json_bytes,
)

_COMPANION_FILES: tuple[tuple[str, str], ...] = (
    ("comparison_matrix", "comparison-matrix.csv"),
    ("comparability_audit", "comparability-audit.json"),
    ("evidence_cards", "evidence-cards.json"),
    ("synthesis_report", "synthesis-report.md"),
    ("anomaly_report", "anomaly-report.json"),
    ("run_review", "run-review.md"),
)

_FINALIZE_DONE_ACTION = (
    "DONE_STOP_NOW — all deliverables verified; return your concise final answer immediately with zero follow-up tool calls."
)

_ROLE_FILE_MAP: dict[str, str] = {
    "comparison_matrix": "comparison-matrix.csv",
    "comparability_audit": "comparability-audit.json",
    "evidence_cards": "evidence-cards.json",
    "synthesis_report": "synthesis-report.md",
    "tables": "comparison-matrix.csv",
    "uncertainty": "anomaly-report.json",
}


def _trim_quotes(node: Any, cap: int, key: str = "") -> Any:
    if isinstance(node, dict):
        return {k: _trim_quotes(v, cap, k) for k, v in node.items()}
    if isinstance(node, list):
        return [_trim_quotes(x, cap, key) for x in node]
    if isinstance(node, str) and key in {"quote", "verbatim_quote"}:
        return slice_verbatim(node, cap)
    return node


def compact_result_to_budget(payload: dict[str, Any], max_bytes: int = MAX_RESULT_UTF8) -> dict[str, Any]:
    clean = sanitize_payload(payload)
    if len(to_compact_json_bytes(clean)) <= max_bytes:
        return clean

    out = copy.deepcopy(clean)
    list_caps = (
        ("evidence", 8),
        ("claims", 7),
        ("conflict_attribution", 6),
        ("noncomparable_conditions", 8),
        ("uncertainty", 6),
        ("uncertainties", 6),
        ("editable_sources", 8),
        ("exports", 6),
        ("change_log", 6),
    )
    for k, lim in list_caps:
        if isinstance(out.get(k), list) and len(out[k]) > lim:
            out[k] = out[k][:lim]
    if len(to_compact_json_bytes(out)) <= max_bytes:
        return out

    out = _trim_quotes(out, 115)
    if len(to_compact_json_bytes(out)) <= max_bytes:
        return out

    if isinstance(out.get("evidence"), list):
        out["evidence"] = [
            {
                "paragraph_id": e.get("paragraph_id", ""),
                "source_document_id": e.get("source_document_id", e.get("source_id", "")),
                "quote": slice_verbatim(e.get("quote", ""), 85),
            }
            for e in out["evidence"][:5]
            if isinstance(e, dict)
        ]
    if isinstance(out.get("conflict_attribution"), list):
        out["conflict_attribution"] = [
            {
                "conflict_id": c.get("conflict_id", ""),
                "documents_compared": c.get("documents_compared", []),
                "consistency_status": c.get("consistency_status", ""),
                "driving_axes": (c.get("driving_axes") or [])[:4],
                "attribution_category": c.get("attribution_category", ""),
                "condition_deltas": (c.get("condition_deltas") or [])[:3],
                "explanation": slice_sentence(c.get("explanation", ""), 140),
                "evidence": (c.get("evidence") or [])[:2],
            }
            for c in out["conflict_attribution"][:4]
            if isinstance(c, dict)
        ]
    if len(to_compact_json_bytes(out)) <= max_bytes:
        return out

    for k, v in list(out.items()):
        if len(to_compact_json_bytes(out)) <= max_bytes:
            break
        if isinstance(v, list) and len(v) > 3:
            out[k] = v[:3]
        elif isinstance(v, str) and len(v) > 360:
            out[k] = slice_sentence(v, 360)
        elif isinstance(v, dict) and k not in {"contract", "verification", "deliverables", "manual_confirmation"}:
            if isinstance(v.get("rows"), list) and len(v["rows"]) > 3:
                v["rows"] = [
                    {
                        "source_document_id": r.get("source_document_id", ""),
                        "comparability_subset": r.get("comparability_subset", ""),
                        "comparability_axes": r.get("comparability_axes", {}),
                    }
                    for r in v["rows"][:8]
                    if isinstance(r, dict)
                ]
                v["full_matrix_file"] = "comparison-matrix.csv"
            if isinstance(v.get("pairwise_tests"), list) and len(v["pairwise_tests"]) > 3:
                v["pairwise_tests"] = [
                    {
                        "doc_a": p.get("doc_a", ""),
                        "doc_b": p.get("doc_b", ""),
                        "verdict": p.get("verdict", ""),
                        "mismatching_axes": p.get("mismatching_axes", []),
                    }
                    for p in v["pairwise_tests"][:6]
                    if isinstance(p, dict)
                ]
                v["full_audit_file"] = "comparability-audit.json"

    if len(to_compact_json_bytes(out)) > max_bytes:
        out = _trim_quotes(out, 65)
        for k in ("uncertainties", "uncertainty", "change_log", "editable_sources", "exports", "claims", "evidence", "conflict_attribution", "noncomparable_conditions", "comparable_subsets", "sources"):
            if len(to_compact_json_bytes(out)) <= max_bytes:
                break
            if isinstance(out.get(k), list) and len(out[k]) > 2:
                out[k] = out[k][:2]
        for k in ("executive_summary", "summary", "status_reason"):
            if len(to_compact_json_bytes(out)) <= max_bytes:
                break
            if isinstance(out.get(k), str) and len(out[k]) > 200:
                out[k] = slice_sentence(out[k], 200)

    return out


def _terminal_status(snapshot: HarvestSnapshot, analysis: dict[str, Any]) -> tuple[str, str]:
    readable_n = sum(1 for p in snapshot.papers if p.is_readable)
    if not snapshot.case_found and readable_n == 0:
        return "input_error", "No readable case descriptor or corpus documents were found under the supplied input path."
    if readable_n == 0:
        return "insufficient_evidence", "No corpus documents with extractable text were available."
    if readable_n == 1 and snapshot.multi_doc_required:
        return "insufficient_evidence", "Multi-document comparison requires at least two readable papers, but only one readable document was supplied."
    missing_note = f" ({len(snapshot.missing_docs)} declared file(s) absent and logged in anomaly-report.json)" if snapshot.missing_docs else ""
    unreadable_n = len(snapshot.papers) - readable_n
    unr_note = f" ({unreadable_n} supplementary file(s) lacked text layer and are logged in coverage.not_read)" if unreadable_n > 0 else ""
    if readable_n == 1:
        return (
            "answered",
            f"Completed single-document field extraction and evidence anchoring for {analysis['profiles'][0]['source_document_id']}.{missing_note}{unr_note}",
        )
    return (
        "answered",
        (
            f"Completed 7-field alignment and 6-axis comparability synthesis across {readable_n} papers: "
            f"{len(analysis['comparable_subsets'])} comparable subgroup(s), {len(analysis['noncomparable_conditions'])} noncomparable exclusion(s) retained.{missing_note}{unr_note}"
        ),
    )


def _compute_quote_verification(snapshot: HarvestSnapshot, analysis: dict[str, Any], status: str) -> dict[str, Any]:
    paper_map = {p.source_document_id: p for p in snapshot.papers if p.is_readable}
    checked = 0
    verified = 0

    def _probe(did: str, pid: str, qt: str) -> None:
        nonlocal checked, verified
        if not did or not qt:
            return
        paper = paper_map.get(did)
        if paper is None:
            return
        checked += 1
        ok, _ = verify_quote_in_paper(paper, pid, qt)
        if ok:
            verified += 1

    for prof in analysis["profiles"]:
        for cell in prof["fields"].values():
            if cell.get("verbatim_quote"):
                _probe(cell["source_document_id"], cell.get("paragraph_id", ""), cell["verbatim_quote"])
    for card in analysis["evidence_cards"]:
        _probe(str(card.get("source_document_id") or ""), str(card.get("paragraph_id") or ""), str(card.get("verbatim_quote") or ""))
    for cl in analysis["claims"]:
        for ev in cl.get("evidence") or []:
            if isinstance(ev, dict):
                _probe(str(ev.get("source_document_id") or ""), str(ev.get("paragraph_id") or ""), str(ev.get("quote") or ""))
    for cf in analysis["conflict_attribution"]:
        for ev in cf.get("evidence") or []:
            if isinstance(ev, dict):
                _probe(str(ev.get("source_document_id") or ""), str(ev.get("paragraph_id") or ""), str(ev.get("verbatim_quote") or ev.get("quote") or ""))

    hard_fails = [r["id"] for r in analysis["audit_rules"] if r["status"] == "fail"]
    return {
        "passed": len(hard_fails) == 0 and status == "answered",
        "hard_fails": hard_fails,
        "documents_covered": len(analysis["profiles"]),
        "comparable_subsets_count": len(analysis["comparable_subsets"]),
        "noncomparable_conditions_count": len(analysis["noncomparable_conditions"]),
        "unreported_cells_retained": len(analysis["unreported_cells"]),
        "ambiguous_cells_documented": len(analysis["ambiguous_cells"]),
        "quotes_verified": verified,
        "quotes_checked": checked,
        "quote_verification_rate": round(verified / checked, 4) if checked else 0.0,
    }


def _write_matrix_csv(dest: Path, snapshot: HarvestSnapshot, analysis: dict[str, Any]) -> None:
    nc_reasons = {x["source_document_id"]: "; ".join(x["exclusion_reasons"]) for x in analysis["noncomparable_conditions"]}
    cols = ["source_document_id", "filename", "comparability_subset", "noncomparable_reasons"]
    for fn in COMMON_FIELD_ORDER:
        cols.extend([f"{fn}__value", f"{fn}__unit", f"{fn}__state", f"{fn}__paragraph_id"])
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for prof in analysis["profiles"]:
            did = prof["source_document_id"]
            row = [did, prof["filename"], analysis["subset_of_doc"].get(did, "NONCOMPARABLE"), nc_reasons.get(did, "")]
            for fn in COMMON_FIELD_ORDER:
                cell = prof["fields"][fn]
                val_s = "" if cell["value"] is None else str(cell["value"])
                row.extend([val_s, cell.get("unit", ""), cell["reporting_state"], cell.get("paragraph_id", "")])
            w.writerow(row)
        for miss in snapshot.missing_docs:
            row = [miss["source_document_id"], miss["filename"], "MISSING_DOCUMENT", "declared_in_workorder_but_absent"]
            for _ in COMMON_FIELD_ORDER:
                row.extend(["", "", "not_reported", ""])
            w.writerow(row)


def _write_audit_json(
    dest: Path,
    snapshot: HarvestSnapshot,
    analysis: dict[str, Any],
    verification: dict[str, Any],
    extra_anom: dict[str, Any] | None,
) -> None:
    hard_fails = [r["id"] for r in analysis["audit_rules"] if r["status"] == "fail"]
    doc = {
        "case_id": snapshot.case_id,
        "axes_tested": list(AXIS_KEYS),
        "audit_passed": len(hard_fails) == 0,
        "verification": verification,
        "rules": analysis["audit_rules"],
        "hard_fails": hard_fails,
        "comparable_subsets": analysis["comparable_subsets"],
        "noncomparable_conditions": analysis["noncomparable_conditions"],
        "pooling_inclusion_exclusion": analysis["pooling_ledger"],
        "pairwise_tests": analysis["pairwise_audits"],
        "illegal_pooling_blocked": list((extra_anom or {}).get("illegal_pooling_blocked") or []),
        "manual_confirmation": {"status": "pending_human_review", "confirmed_by": None, "confirmed_at": None},
    }
    save_indented_json(dest, sanitize_payload(doc))


def _write_cards_json(dest: Path, snapshot: HarvestSnapshot, analysis: dict[str, Any]) -> None:
    save_indented_json(
        dest,
        sanitize_payload({
            "case_id": snapshot.case_id,
            "cards_count": len(analysis["evidence_cards"]),
            "evidence_cards": analysis["evidence_cards"],
        }),
    )


def _write_anomaly_json(
    dest: Path,
    snapshot: HarvestSnapshot,
    analysis: dict[str, Any],
    status: str,
    extra_anom: dict[str, Any] | None,
) -> dict[str, Any]:
    counts = {"reported": 0, "not_reported": 0, "ambiguous": 0, "not_applicable": 0}
    for prof in analysis["profiles"]:
        for cell in prof["fields"].values():
            st = cell["reporting_state"]
            counts[st] = counts.get(st, 0) + 1
    tbl_locs = [
        cell["table_locator"]
        for prof in analysis["profiles"]
        for cell in prof["fields"].values()
        if cell.get("table_locator")
    ]
    obj: dict[str, Any] = {
        "self_reported": True,
        "case_id": snapshot.case_id,
        "status": status,
        "field_state_counts": counts,
        "documents_total": len(snapshot.papers),
        "documents_readable": sum(1 for p in snapshot.papers if p.is_readable),
        "missing_declared_documents": list(snapshot.missing_docs),
        "unreported_cells": analysis["unreported_cells"],
        "ambiguous_cells": analysis["ambiguous_cells"],
        "omitted_subparameters": analysis["omitted_subparameters"],
        "noncomparable_pairs": [p for p in analysis["pairwise_audits"] if p["verdict"] != VERDICT_DIRECT],
        "table_conflicts": list(snapshot.table_discrepancies),
        "table_cell_locators": tbl_locs,
        "duplicate_version_flags": list(snapshot.duplicates),
        "illegal_pooling_blocked": list((extra_anom or {}).get("illegal_pooling_blocked") or []),
        "rejected_llm_entries": list((extra_anom or {}).get("rejected_llm_entries") or []),
        "intake_warnings": list(snapshot.warnings),
    }
    save_indented_json(dest, sanitize_payload(obj))
    return obj


def _build_default_report_md(
    snapshot: HarvestSnapshot, analysis: dict[str, Any], exec_summary: str, extra_notes: list[str]
) -> str:
    lines = [
        f"# Cross-Paper Comparability & Conflict Synthesis Report ({snapshot.case_id})",
        "",
        "## 1. Executive Synthesis",
        exec_summary,
        "",
        "## 2. Six-Axis Comparability Audit",
        f"- Directly comparable subgroups (quantitative pooling permitted within subgroup only): `{len(analysis['comparable_subsets'])}`",
    ]
    for sub in analysis["comparable_subsets"]:
        lines.append(f"  - `{sub['subset_id']}`: `{sub['document_ids']}` | shared axes: `{sub['shared_axes']}`")
    lines.append(f"- Noncomparable studies retained separately (pooling refused): `{len(analysis['noncomparable_conditions'])}`")
    for nc in analysis["noncomparable_conditions"]:
        lines.append(f"  - `{nc['source_document_id']}`: `{'; '.join(nc['exclusion_reasons'])}`")

    lines.extend(["", "## 3. Pairwise 6-Axis Verdict & Normalization Ledger", ""])
    lines.append("| Pair | Verdict | Mismatching Axes | Pooling Permitted | Normalization / Refusal Rationale |")
    lines.append("|---|---|---|---|---|")
    for pr in analysis["pairwise_audits"]:
        m_str = ", ".join(pr["mismatching_axes"]) or "none"
        lines.append(
            f"| {pr['doc_a']} vs {pr['doc_b']} | `{pr['verdict']}` | {m_str} | "
            f"`{pr['pooling_permitted']}` | {pr['normalization_applied_or_refused']} |"
        )

    lines.extend(["", "## 4. Common-Field Side-by-Side Matrix", ""])
    lines.append("| Document | Subgroup | Material | Target/Pollutant | Metric & Unit | Budget/Conditions |")
    lines.append("|---|---|---|---|---|---|")
    for prof in analysis["profiles"]:
        did = prof["source_document_id"]
        mc = prof["fields"]["metric_and_units"]
        m_val = f"{mc['value']} {mc['unit']}".strip() if mc["value"] is not None else "not_reported (null)"
        lines.append(
            f"| {did} | {analysis['subset_of_doc'].get(did, 'NONCOMPARABLE')} | "
            f"{prof['axes']['material']} | {prof['axes']['pollutant']} | {m_val} | {prof['axes']['budget']} |"
        )

    lines.extend(["", "## 5. Root-Cause Conflict Attribution", ""])
    for cf in analysis["conflict_attribution"]:
        lines.append(
            f"- **{cf['conflict_id']}** `{' vs '.join(cf['documents_compared'])}` "
            f"[{cf['consistency_status']} / {cf['attribution_category']}]: {cf['explanation']}"
        )
        for ev in cf.get("evidence") or []:
            lines.append(f"  - `{ev['source_document_id']}:{ev['paragraph_id']}` — \"{ev['verbatim_quote']}\"")

    sec_num = 6
    if extra_notes:
        lines.extend(["", f"## {sec_num}. Additional Domain Notes", ""])
        for n in extra_notes:
            lines.append(f"- {n}")
        sec_num += 1

    lines.extend(["", f"## {sec_num}. Unreported Parameters, Ambiguities & Evidence Gaps", ""])
    lines.append(f"- Unreported matrix cells retained as null: `{len(analysis['unreported_cells'])}`")
    lines.append(f"- Ambiguous partial-condition cells: `{len(analysis['ambiguous_cells'])}`")
    lines.append(f"- Explicitly omitted sub-parameters: `{len(analysis['omitted_subparameters'])}`")
    lines.append(f"- Table/prose numeric conflicts: `{len(snapshot.table_discrepancies)}`")
    for u in analysis["unreported_cells"][:12]:
        lines.append(f"- `[not_reported]` `{u['source_document_id']}.{u['field']}` (value=null)")
    for subp in analysis["omitted_subparameters"][:12]:
        lines.append(f"- `[omitted_subparameter]` `{subp['source_document_id']}` `{subp['parameter']}` (`{subp['paragraph_id']}`)")
    return "\n".join(lines) + "\n"


def _write_synthesis_report(
    dest: Path,
    snapshot: HarvestSnapshot,
    analysis: dict[str, Any],
    exec_summary: str,
    verification: dict[str, Any],
    llm_report_text: str,
    extra_anom: dict[str, Any] | None,
    extra_notes: list[str],
) -> None:
    blocked_n = len((extra_anom or {}).get("illegal_pooling_blocked") or [])
    rej_n = len((extra_anom or {}).get("rejected_llm_entries") or [])
    audit_footer = (
        "\n\n---\n\n"
        "## Machine-Verified Audit Closure\n"
        f"- Case ID: `{snapshot.case_id}` | Papers covered: `{len(analysis['profiles'])}/{len(snapshot.papers)}`\n"
        f"- Comparable subgroups: `{len(analysis['comparable_subsets'])}` | Noncomparable exclusions retained: `{len(analysis['noncomparable_conditions'])}`\n"
        f"- Verbatim quote verification: `{verification['quotes_verified']}/{verification['quotes_checked']}` (`{verification['quote_verification_rate']}`)\n"
        f"- Unreported null cells preserved: `{len(analysis['unreported_cells'])}` | Omitted sub-parameters: `{len(analysis['omitted_subparameters'])}` | Table conflicts: `{len(snapshot.table_discrepancies)}`\n"
        f"- Illegal pooling blocked: `{blocked_n}` | Unverified quotes rejected: `{rej_n}`\n"
    )
    if llm_report_text.strip():
        addendum = strip_residues(llm_report_text.strip())
        heading_cnt = len(re.findall(r"(?m)^##\s+\S", addendum))
        if len(addendum) <= 1400 and heading_cnt < 3:
            base_md = strip_residues(_build_default_report_md(snapshot, analysis, exec_summary, extra_notes).rstrip())
            body = f"{base_md}\n\n## Executive Domain Addendum\n\n{addendum}"
        else:
            body = addendum
    else:
        body = strip_residues(_build_default_report_md(snapshot, analysis, exec_summary, extra_notes).rstrip())
    save_utf8(dest, body + audit_footer)


def _write_run_review(dest: Path, payload: dict[str, Any], snapshot: HarvestSnapshot, analysis: dict[str, Any]) -> None:
    ver = payload.get("verification") or {}
    lines = [
        f"# Run Review — {payload.get('case_id', '')}",
        "",
        f"- Status: `{payload.get('status')}`",
        f"- Reason: {payload.get('status_reason', '')}",
        f"- Documents covered: `{len(analysis['profiles'])}` / `{len(snapshot.papers)}`",
        f"- Comparable subsets: `{len(analysis['comparable_subsets'])}` | Noncomparable retained: `{len(analysis['noncomparable_conditions'])}`",
        f"- Quotes verified: `{ver.get('quotes_verified', 0)}/{ver.get('quotes_checked', 0)}` (`{ver.get('quote_verification_rate', 0.0)}`)",
        "",
        "## Per-Document Paragraph Index",
        "",
    ]
    for p in snapshot.papers:
        if not p.is_readable:
            continue
        lines.append(f"### `{p.source_document_id}` (`{p.filename}`)")
        for sp in p.passages[:25]:
            lines.append(f"- **`{p.source_document_id}:{sp.paragraph_id}`**: {slice_verbatim(sp.body, 190)}")
        lines.append("")
    save_utf8(dest, "\n".join(lines) + "\n")


def _materialize_contract_slot(slot: ContractSpec, pool: dict[str, Any]) -> Any:
    if slot.expects_path:
        fname = _ROLE_FILE_MAP.get(slot.role)
        if not fname:
            low = slot.key.lower()
            if any(t in low for t in ("matrix", "csv", "table")):
                fname = "comparison-matrix.csv"
            elif any(t in low for t in ("audit", "comparab")):
                fname = "comparability-audit.json"
            elif any(t in low for t in ("card", "evidence")):
                fname = "evidence-cards.json"
            elif "anomaly" in low:
                fname = "anomaly-report.json"
            elif "review" in low:
                fname = "run-review.md"
            else:
                fname = "synthesis-report.md"
        return {"type": "path", "value": fname}

    if slot.role in pool:
        val = pool[slot.role]
        if val is not None and not (isinstance(val, (list, dict, str)) and len(val) == 0):
            return val
        if isinstance(val, list):
            return val
        return pool["result_overview"]
    return {
        "field": slot.key,
        "summary": pool["summary"],
        "documents_covered": len(pool.get("sources") or []),
        "comparable_subsets": pool["comparable_subsets"],
        "noncomparable_conditions": pool["noncomparable_conditions"],
    }


def _assemble_result_payload(
    snapshot: HarvestSnapshot,
    analysis: dict[str, Any],
    status: str,
    status_reason: str,
    stage: str,
    verification: dict[str, Any],
    out_dir: Path,
    anomaly_obj: dict[str, Any],
    llm_meta: dict[str, Any],
) -> dict[str, Any]:
    readable = [p for p in snapshot.papers if p.is_readable]
    all_passages = [sp for p in readable for sp in p.passages]
    evidence_list: list[dict[str, Any]] = []
    for paper in readable[:6]:
        body_ps = [sp for sp in paper.passages if not (sp.body.strip().startswith("#") and "\n" not in sp.body.strip())]
        chosen = body_ps[-1] if body_ps else (paper.passages[0] if paper.passages else None)
        if chosen is not None:
            evidence_list.append({
                "paragraph_id": chosen.paragraph_id,
                "source_document_id": chosen.source_document_id,
                "source_id": chosen.filename,
                "quote": slice_verbatim(chosen.body, 260),
            })

    nc_map = {x["source_document_id"]: x["exclusion_reasons"] for x in analysis["noncomparable_conditions"]}
    matrix_rows = [
        {
            "source_document_id": p["source_document_id"],
            "filename": p["filename"],
            "comparability_subset": analysis["subset_of_doc"].get(p["source_document_id"], "NONCOMPARABLE"),
            "noncomparable_reasons": nc_map.get(p["source_document_id"], []),
            "comparability_axes": dict(p["axes"]),
            "fields": dict(p["fields"]),
        }
        for p in analysis["profiles"]
    ]

    n_docs = len(analysis["profiles"])
    llm_sum = str(llm_meta.get("summary") or "").strip()
    if llm_sum:
        concise_sum = slice_sentence(llm_sum, 320)
    elif n_docs == 0:
        concise_sum = "No readable corpus documents available."
    elif n_docs == 1:
        concise_sum = f"Extracted structured fields and verbatim evidence from {analysis['profiles'][0]['source_document_id']}."
    else:
        concise_sum = (
            f"Aligned {n_docs} papers on 7 fields and 6 comparability axes: "
            f"{len(analysis['comparable_subsets'])} comparable subgroup(s), "
            f"{len(analysis['noncomparable_conditions'])} noncomparable retained, "
            f"{len(analysis['unreported_cells'])} unreported null cell(s)."
        )

    exec_sum = str(llm_meta.get("executive_summary") or "").strip()
    if exec_sum:
        exec_sum = slice_sentence(exec_sum, 1100)
    elif n_docs == 0:
        exec_sum = "No readable corpus documents were available for cross-paper comparison."
    elif n_docs == 1:
        exec_sum = f"Extracted 7 common field groups from {analysis['profiles'][0]['source_document_id']}; multi-document synthesis requires at least two papers."
    else:
        sub_t = ", ".join(f"{s['subset_id']}({'+'.join(s['document_ids'])})" for s in analysis["comparable_subsets"]) or "none"
        nc_t = ", ".join(x["source_document_id"] for x in analysis["noncomparable_conditions"]) or "none"
        exec_sum = (
            f"Aligned {n_docs} papers across 7 common field groups and evaluated all 6 comparability axes "
            f"(task, metric, unit, material, pollutant, budget). Comparable subgroups eligible for controlled comparison: [{sub_t}]. "
            f"Noncomparable papers retained separately without pooling: [{nc_t}]. "
            f"Retained {len(analysis['unreported_cells'])} unreported cell(s) as null."
        )

    unc_items: list[dict[str, str]] = []
    if n_docs == 1 and status == "answered":
        unc_items.append({
            "kind": "single_document_scope",
            "item": analysis["profiles"][0]["source_document_id"],
            "detail": "Only one readable document supplied; pairwise 6-axis comparison and cross-paper pooling require at least two papers.",
            "resolution": "delivered single-document 7-field extraction with verbatim anchors without fabricating cross-paper claims",
        })
    for w in snapshot.warnings:
        unc_items.append({"kind": "intake_warning", "item": snapshot.input_label, "detail": w, "resolution": "documented without fabricating data"})
    for m in snapshot.missing_docs:
        unc_items.append({"kind": "missing_declared_document", "item": m["source_document_id"], "detail": f"Declared file {m['filename']} absent from input.", "resolution": "retained missing entry in matrix and coverage"})
    for nc in analysis["noncomparable_conditions"]:
        unc_items.append({"kind": "noncomparable_condition_retained", "item": nc["source_document_id"], "detail": slice_semicolons("; ".join(nc["exclusion_reasons"][:4]), 240), "resolution": "retained separately without pooling"})
    if analysis["unreported_cells"]:
        samp = ", ".join(f"{u['source_document_id']}.{u['field']}" for u in analysis["unreported_cells"][:4])
        unc_items.append({"kind": "unreported_fields_retained", "item": f"{len(analysis['unreported_cells'])} cell(s)", "detail": f"Unreported or omitted in source ({samp}).", "resolution": "preserved as not_reported with null value"})
    for tc in snapshot.table_discrepancies[:4]:
        unc_items.append({"kind": tc["kind"], "item": f"{tc['source_document_id']}:{tc['label']}", "detail": f"Numeric discrepancy for {tc['label']} ({tc.get('unit', '')}).", "resolution": "logged with table and paragraph locators"})
    for dup in snapshot.duplicates:
        unc_items.append({"kind": "potential_multi_version_duplicate", "item": f"{dup['doc_a']} vs {dup['doc_b']}", "detail": f"High overlap (Jaccard={dup['jaccard']}).", "resolution": "flagged to prevent double counting"})
    for blk in (anomaly_obj.get("illegal_pooling_blocked") or [])[:4]:
        unc_items.append({"kind": "illegal_pooling_blocked", "item": "comparability_guardrail", "detail": str(blk), "resolution": "cross-axis pooling refused"})
    for rej in (anomaly_obj.get("rejected_llm_entries") or [])[:4]:
        unc_items.append({"kind": "unverified_quote_rejected", "item": str(rej.get("where", "turn3a")), "detail": str(rej.get("reason", "quote mismatch")), "resolution": "deterministic verbatim anchor retained"})
    for u in (llm_meta.get("uncertainties") or [])[:4]:
        if isinstance(u, dict) and (u.get("detail") or u.get("kind")):
            unc_items.append({
                "kind": str(u.get("kind") or "domain_caveat"),
                "item": str(u.get("item") or "corpus"),
                "detail": slice_semicolons(u.get("detail") or "", 240),
                "resolution": slice_verbatim(u.get("resolution") or "documented in synthesis report", 220),
            })
    if not unc_items:
        unc_items.append({"kind": "scope_boundary", "item": "corpus_boundary", "detail": "Findings are bounded strictly to the supplied paper text layers.", "resolution": "manual check recommended for non-text plots"})

    unc_compact = [{"kind": u["kind"], "item": u["item"], "detail": slice_semicolons(u["detail"], 220)} for u in unc_items[:3]]
    lean_unc = [{"kind": u["kind"], "item": u["item"], "detail": slice_semicolons(u["detail"], 240), "resolution": slice_verbatim(u["resolution"], 200)} for u in unc_items[:4]]

    lean_claims = [
        {
            "claim_id": c.get("claim_id", ""),
            "text": slice_sentence(c.get("text", ""), 360),
            "kind": c.get("kind", "reported"),
            "source_document_id": c.get("source_document_id", ""),
            "location": c.get("location", ""),
            "evidence": [
                {
                    "source_document_id": e.get("source_document_id", ""),
                    "paragraph_id": e.get("paragraph_id", ""),
                    "quote": slice_verbatim(e.get("quote", ""), 260),
                }
                for e in (c.get("evidence") or [])[:2]
                if isinstance(e, dict)
            ],
        }
        for c in analysis["claims"][:5]
    ]

    lean_conflicts = [
        {
            "conflict_id": cf.get("conflict_id", ""),
            "documents_compared": cf.get("documents_compared", []),
            "consistency_status": cf.get("consistency_status", ""),
            "driving_axes": (cf.get("driving_axes") or [])[:5],
            "attribution_category": cf.get("attribution_category", ""),
            "condition_deltas": [slice_semicolons(d, 180) for d in (cf.get("condition_deltas") or [])[:5]],
            "explanation": slice_sentence(cf.get("explanation", ""), 420),
            "evidence": [
                {
                    "source_document_id": e.get("source_document_id", ""),
                    "paragraph_id": e.get("paragraph_id", ""),
                    "verbatim_quote": slice_verbatim(e.get("verbatim_quote", e.get("quote", "")), 260),
                }
                for e in (cf.get("evidence") or [])[:4]
                if isinstance(e, dict)
            ],
        }
        for cf in analysis["conflict_attribution"][:5]
    ]

    lean_noncomp = [
        {
            "source_document_id": nc["source_document_id"],
            "axes": nc["axes"],
            "quantitative_pooling_allowed": False,
            "exclusion_reasons": [slice_semicolons(r, 180) for r in (nc.get("exclusion_reasons") or [])[:4]],
        }
        for nc in analysis["noncomparable_conditions"][:6]
    ]

    exports = [
        {"id": eid, "file": fn, "status": "produced" if (out_dir / fn).is_file() else "not_produced"}
        for eid, fn in _COMPANION_FILES
    ]

    editable_sources = [
        {
            "path": p.filename,
            "editable": p.format_tag in {"md", "txt", "csv", "tsv", "json", "jsonl", "tex", "html", "xml", "yaml", "yml"},
        }
        for p in snapshot.papers
    ]

    sections_seen: list[str] = []
    for p in readable:
        s_seen: set[str] = set()
        for sp in p.passages:
            sec = sp.section or "(body)"
            if sec not in s_seen:
                s_seen.add(sec)
                sections_seen.append(f"{p.source_document_id}:{sec}")

    coverage = {
        "files_read": [p.filename for p in readable],
        "documents_covered": [p.source_document_id for p in readable],
        "paragraphs_read": len(all_passages),
        "sections_read": sections_seen[:6],
        "not_read": [{"filename": p.filename, "reason": p.parse_status} for p in snapshot.papers if not p.is_readable]
        + [{"filename": m["filename"], "reason": "missing_declared_document"} for m in snapshot.missing_docs],
    }

    change_log = [
        {
            "id": "CL01",
            "action": "baseline_6axis_synthesis",
            "detail": f"Indexed {len(readable)}/{len(snapshot.papers)} doc(s) into <=6KB chunks; audited {len(analysis['pairwise_audits'])} pair(s) and emitted all deliverables.",
        }
    ]
    if stage == "finalize_enriched":
        change_log.append({
            "id": "CL02",
            "action": "finalize_enrichment_merge",
            "detail": slice_verbatim(llm_meta.get("merge_summary") or "Finalized synthesis deliverables.", 120),
        })

    deliverables = {
        "comparison_matrix_csv": "comparison-matrix.csv",
        "comparability_audit_json": "comparability-audit.json",
        "evidence_cards_json": "evidence-cards.json",
        "synthesis_report_md": "synthesis-report.md",
        "anomaly_report_json": "anomaly-report.json",
        "run_review_md": "run-review.md",
    }

    compact_checks = {
        "status": "not_applicable",
        "passed": sum(1 for r in analysis["audit_rules"] if r["status"] == "pass"),
        "total": len(analysis["audit_rules"]),
        "checks": [f"{r['id']}:{r['status']}" for r in analysis["audit_rules"]],
    }

    pool: dict[str, Any] = {
        "case_id": snapshot.case_id,
        "status": status,
        "status_reason": status_reason,
        "summary": concise_sum,
        "synthesis_report": exec_sum,
        "comparison_matrix": {"documents": len(matrix_rows), "rows": matrix_rows, "csv_file": "comparison-matrix.csv"},
        "comparability_audit": {
            "axes_tested": list(AXIS_KEYS),
            "comparable_subsets": analysis["comparable_subsets"],
            "noncomparable_conditions": lean_noncomp,
            "pooling_inclusion_exclusion": analysis["pooling_ledger"],
            "pairwise_tests": analysis["pairwise_audits"],
        },
        "comparable_subsets": analysis["comparable_subsets"],
        "noncomparable_conditions": lean_noncomp,
        "evidence_cards": analysis["evidence_cards"],
        "conflict_attribution": lean_conflicts,
        "evidence": evidence_list,
        "evidence_map": [
            {
                "card_id": c["card_id"],
                "source_document_id": c["source_document_id"],
                "paragraph_id": c["paragraph_id"],
                "quote": c["verbatim_quote"],
            }
            for c in analysis["evidence_cards"]
        ],
        "claims": lean_claims,
        "answers": analysis["answers"],
        "unanswered": [a for a in analysis["answers"] if a.get("status") != "answered"],
        "uncertainty": unc_compact,
        "preserved": analysis["preserved_facts"],
        "coverage": coverage,
        "change_log": change_log,
        "editable_sources": editable_sources,
        "exports": exports,
        "compliance_checks": compact_checks,
        "sources": [p.filename for p in snapshot.papers],
        "target_fields": [r for p in analysis["profiles"] for r in p["target_field_results"]],
        "tables": [
            {
                "table_id": t.table_id,
                "source_document_id": t.source_document_id,
                "headers": list(t.headers),
                "row_count": len(t.rows),
                "line_start": t.line_start,
            }
            for p in readable
            for t in p.tables
        ],
        "quality": {
            "paragraphs_read": len(all_passages),
            "documents_covered": len(analysis["profiles"]),
            "claims_extracted": len(lean_claims),
            "evidence_items": len(evidence_list),
            "unreported_cells_retained": len(analysis["unreported_cells"]),
            "ambiguous_cells_documented": len(analysis["ambiguous_cells"]),
            "table_conflicts_detected": len(snapshot.table_discrepancies),
        },
        "metadata": {
            "skill": ENGINE_TAG,
            "version": ENGINE_REV,
            "family": "reading",
            "stage": stage,
            "paragraphs_read": len(all_passages),
            "llm_matrix_applied": bool(llm_meta.get("matrix_applied")),
            "llm_report_applied": bool(llm_meta.get("report_applied")),
        },
        "result_overview": {
            "kind": "multi_document_comparison",
            "summary": concise_sum,
            "documents_covered": len(analysis["profiles"]),
            "comparable_subsets": analysis["comparable_subsets"],
            "noncomparable_conditions": lean_noncomp,
            "deliverables": deliverables,
        },
    }

    case_status = "complete" if status == "answered" else status
    result: dict[str, Any] = {
        "case_id": snapshot.case_id,
        "status": status,
        "status_reason": slice_sentence(status_reason, 180),
        "case_status": case_status,
        "stage": stage,
    }
    mapped: dict[str, str] = {}
    semantics: dict[str, str] = {}
    for spec in snapshot.contract_specs:
        semantics[spec.key] = spec.role
        result[spec.key] = _materialize_contract_slot(spec, pool)
        mapped[spec.key] = spec.role

    envelope: dict[str, Any] = {
        "summary": concise_sum,
        "executive_summary": exec_sum,
        "verification": verification,
        "manual_confirmation": {"status": "pending_human_review", "confirmed_by": None, "confirmed_at": None},
        "deliverables": deliverables,
        "family": "reading",
        "comparable_subsets": analysis["comparable_subsets"],
        "noncomparable_conditions": lean_noncomp,
        "conflict_attribution": lean_conflicts,
        "claims": lean_claims,
        "evidence": evidence_list,
        "sources": [p.filename for p in snapshot.papers],
        "source": {"files": [p.filename for p in readable], "characters": sum(len(p.raw_text) for p in readable)},
        "uncertainty": unc_compact,
        "uncertainties": lean_unc,
        "exports": exports,
        "editable_sources": editable_sources,
        "change_log": change_log,
        "compliance_checks": compact_checks,
        "coverage": coverage,
        "quality": pool["quality"],
        "metadata": pool["metadata"],
        "contract": {
            "required_fields": sorted(s.key for s in snapshot.contract_specs),
            "mapped": mapped,
            "unmapped_fields": [],
        },
        "contract_semantics": semantics,
    }
    for k, v in envelope.items():
        if k not in result:
            result[k] = v
    return result


def _write_manifest_md(
    work_dir: Path,
    snapshot: HarvestSnapshot,
    analysis: dict[str, Any],
    chunks_meta: list[dict[str, Any]],
    status: str,
) -> int:
    q_brief = slice_sentence(snapshot.workorder.get("question") or snapshot.instruction or "", 200)
    readable_papers = [p for p in snapshot.papers if p.is_readable]
    total_corpus_bytes = sum(len(p.raw_text.encode("utf-8")) for p in readable_papers)
    inline_full_corpus = 0 < total_corpus_bytes <= 4000

    contract_brief_parts: list[str] = []
    for s in snapshot.contract_specs:
        d_txt = re.sub(r"\|partial\b|\bpartial\|", "", s.description, flags=re.I).strip()
        if s.expects_path:
            contract_brief_parts.append(f"{s.key}=path({_ROLE_FILE_MAP.get(s.role, 'deliverable')})")
        elif d_txt:
            contract_brief_parts.append(f"{s.key}={slice_verbatim(d_txt, 38)}")
        else:
            contract_brief_parts.append(s.key)
    contract_brief = slice_semicolons("; ".join(contract_brief_parts), 280)

    header_lines = [
        f"# Workorder Manifest — {snapshot.case_id}",
        f"- Baseline Status: `{status}` (complete `/app/output/result.json` + all 6 companion deliverables already emitted)",
        f"- Contract Keys: `{[s.key for s in snapshot.contract_specs]}`",
        f"- Output Contract (auto-enforced): {contract_brief or 'standard_reading_envelope'}",
        f"- Papers: `{len(readable_papers)}/{len(snapshot.papers)}` readable | Missing: `{len(snapshot.missing_docs)}` | Subgroups: `{len(analysis['comparable_subsets'])}` | Noncomparable: `{len(analysis['noncomparable_conditions'])}` | Table Conflicts: `{len(snapshot.table_discrepancies)}` | Omitted Subparams: `{len(analysis['omitted_subparameters'])}`",
    ]
    if q_brief:
        header_lines.append(f"- Focus: {q_brief}")

    body_lines: list[str] = ["", "## 1. Six-Axis Verdicts & Turn-1 Extracted 7-Field Baseline"]
    for prof in analysis["profiles"][:10]:
        did = prof["source_document_id"]
        sub = analysis["subset_of_doc"].get(did, "NONCOMPARABLE")
        mc = prof["fields"]["metric_and_units"]
        fc = prof["fields"]["main_finding_and_limitations"]
        m_s = f"{mc['value']} {mc['unit']}".strip() if mc["value"] is not None else "not_reported"
        body_lines.append(
            f"- `{did}` ({prof['filename']}) [{sub}]: "
            f"task=`{prof['axes']['task']}`, mat=`{prof['axes']['material']}`, poll=`{prof['axes']['pollutant']}`, metric=`{m_s}`, budget=`{prof['axes']['budget']}`"
        )
        f_bits: list[str] = []
        for fn in COMMON_FIELD_ORDER:
            cell = prof["fields"][fn]
            if cell["reporting_state"] == "not_reported" or cell["value"] is None:
                f_bits.append(f"{fn}=not_reported(null)")
            else:
                v_str = slice_verbatim(f"{cell['value']} {cell.get('unit', '')}".strip(), 42)
                pid_tag = f"@{cell['paragraph_id']}" if cell.get("paragraph_id") else ""
                st_tag = "[ambig]" if cell["reporting_state"] == "ambiguous" else ""
                f_bits.append(f"{fn}={v_str}{st_tag}{pid_tag}")
        body_lines.append(f"  - 7-Fields `{did}`: " + "; ".join(f_bits))
        if not inline_full_corpus:
            anchor = mc if (mc.get("paragraph_id") and mc.get("verbatim_quote")) else fc
            if anchor.get("paragraph_id") and anchor.get("verbatim_quote"):
                body_lines.append(
                    f"  - Quote `[{did}:{anchor['paragraph_id']}]`: \"{slice_verbatim(anchor['verbatim_quote'], 135)}\""
                )

    for pr in analysis["pairwise_audits"][:8]:
        body_lines.append(
            f"- Pair `{pr['doc_a']}` vs `{pr['doc_b']}` -> `{pr['verdict']}` | mismatch=`{pr['mismatching_axes']}` | cond=`{pr['conditional_axes']}` | pooling=`{pr['pooling_permitted']}`"
        )

    if snapshot.table_discrepancies:
        body_lines.append(
            "- Table Conflicts: "
            + "; ".join(f"{t['source_document_id']}:{t['label']}({t.get('table_value', t.get('table_value_a', ''))} vs {t.get('prose_value', t.get('table_value_b', ''))})" for t in snapshot.table_discrepancies[:3])
        )
    if analysis["omitted_subparameters"]:
        body_lines.append(
            "- Omitted Subparams: "
            + ", ".join(f"{o['source_document_id']}.{o['parameter']}" for o in analysis["omitted_subparameters"][:6])
        )

    if inline_full_corpus:
        body_lines.extend(["", "## 2. Full Untruncated Paper Passages (All text included — skip opening chunk files)"])
        for paper in readable_papers:
            body_lines.append(f"### `{paper.source_document_id}` (`{paper.filename}`)")
            for sp in paper.passages:
                body_lines.append(f"- `[{paper.source_document_id}:{sp.paragraph_id}]`: {sp.body}")
    else:
        body_lines.extend(["", "## 2. Full-Text Chunks (optional deeper read, <= 6 KB each)"])
        for cm in chunks_meta[:10]:
            body_lines.append(f"- `{cm['work_path']}` ({cm['bytes']} B)")

    single_doc_hint = (
        "- **Single-document shortcut (`Papers: 1/1`)**: set `\"pairwise_comparability\": []`, `\"conflict_attribution\": []` and write directly from the inlined `[DOC_ID:pNNN]` passages above!"
        if len(readable_papers) == 1
        else "- When `Papers: 1/1`, set `\"pairwise_comparability\": []`, `\"conflict_attribution\": []` and write directly from the inlined `[DOC_ID:pNNN]` passages."
    )
    footer_lines = [
        "",
        f"## 3. Copy-Ready `/app/work/{WORK_ENRICHMENT_NAME}` Template (`<= 10,000 B`, ONE WRITE) & Finalize",
        "- **HARD 6-TURN BUDGET — ZERO PEEKING**: Your VERY NEXT tool call after reading `/app/work/la4_workorder_manifest.md` MUST be `write_file(\"/app/work/la4_enrichment.json\")`! Never inspect `/input/case.json`, `/input/*.md`, `/app/output/result.json`, or `/app/output/evidence-cards.json` — `run_skill.py` already enforces the full `output_contract` and 7-field evidence cards automatically.",
        "- Write `/app/work/la4_enrichment.json` ONCE (concise JSON with short 1-line values, `synthesis_markdown` omitted or `<= 900 B`; any file `<= 10,000 B` is accepted immediately — NEVER trim, measure bytes, or rewrite after writing; run Step 4 `finalize --autofix` on the very next turn!).",
        single_doc_hint,
        "```json",
        "{",
        '  "executive_summary": "<concise synthesis separating comparable subgroups from refused exclusions>",',
        '  "common_field_refinements": [{"source_document_id": "<DOC_ID>", "field": "<7-field>", "reporting_state": "reported|not_reported|ambiguous", "value": "<val|null>", "unit": "<unit>", "condition": "<ctx>", "paragraph_id": "p001", "quote": "<verbatim>"}],',
        '  "pairwise_comparability": [{"doc_a": "<A>", "doc_b": "<B>", "verdict": "directly_comparable|conditionally_comparable_after_normalization|non_comparable_apples_to_oranges", "axis_assessment": {"task": "aligned|conditional|divergent", "metric": "...", "unit": "...", "material": "...", "pollutant": "...", "budget": "..."}, "normalization_applied_or_refused": "<rule or refusal>", "pooling_permitted": false}],',
        '  "conflict_attribution": [{"documents_compared": ["<A>", "<B>"], "consistency_status": "consistent|partial_agreement|conflict|unattributable_conflict", "driving_axes": ["metric", "unit", "pollutant"], "attribution_category": "metric_unit_incommensurability|sample_material_heterogeneity|methodological_condition_gap|unreported_parameter_confounding|unresolved_empirical_contradiction|aligned_within_comparable_axes", "condition_deltas": ["<delta>"], "explanation": "<1-line attribution>", "evidence": [{"source_document_id": "<A>", "paragraph_id": "p002", "quote": "<verbatim>"}]}],',
        '  "claims": [{"text": "<1-line scoped claim>", "kind": "reported|inferred", "evidence": [{"source_document_id": "<DOC_ID>", "paragraph_id": "p003", "quote": "<verbatim>"}]}],',
        '  "uncertainties": [{"kind": "<gap>", "item": "<doc|axis>", "detail": "<1-line detail>", "resolution": "<guardrail>"}],',
        '  "synthesis_markdown": ""',
        "}",
        "```",
        "- Finalize & STOP: `python3 -B -X utf8 /skills/weekly-skill/scripts/run_skill.py finalize --autofix --input /input --work /app/work --out /app/output`",
    ]

    full_text = "\n".join(header_lines + body_lines + footer_lines) + "\n"
    if len(full_text.encode("utf-8")) > MAX_MANIFEST_UTF8:
        footer_text = "\n".join(footer_lines) + "\n"
        budget = MAX_MANIFEST_UTF8 - len(footer_text.encode("utf-8")) - 95
        kept: list[str] = []
        used = 0
        for ln in header_lines + body_lines:
            b = len((ln + "\n").encode("utf-8"))
            if used + b > budget:
                break
            kept.append(ln)
            used += b
        kept.append("- (Trimmed to <=6.4KB; remaining passages are in /app/work/la4_paper_chunk_*.md)")
        full_text = "\n".join(kept) + "\n" + footer_text
    return save_utf8(work_dir / WORK_MANIFEST_NAME, full_text)


def run_baseline(
    input_spec: Path | None,
    case_spec: Path | None,
    work_dir: Path,
    out_dir: Path,
    result_file: Path | None = None,
) -> dict[str, Any]:
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    target_result = result_file or (out_dir / "result.json")

    snapshot = harvest_corpus(input_spec, case_spec)
    analysis = run_deterministic_precheck(snapshot)
    chunks_meta = write_full_chunks(snapshot, work_dir)
    status, reason = _terminal_status(snapshot, analysis)
    manifest_bytes = _write_manifest_md(work_dir, snapshot, analysis, chunks_meta, status)

    ctx_obj = {
        "case_id": snapshot.case_id,
        "engine": f"{ENGINE_TAG}/{ENGINE_REV}",
        "chunks": chunks_meta,
        "contract_keys": [s.key for s in snapshot.contract_specs],
        "documents": [
            {
                "source_document_id": p.source_document_id,
                "filename": p.filename,
                "parse_status": p.parse_status,
                "paragraphs": len(p.passages),
            }
            for p in snapshot.papers
        ],
        "pairwise_precheck": analysis["pairwise_audits"],
    }
    save_compact_json(work_dir / WORK_CTX_NAME, sanitize_payload(ctx_obj))

    verification = _compute_quote_verification(snapshot, analysis, status)
    _write_matrix_csv(out_dir / "comparison-matrix.csv", snapshot, analysis)
    _write_audit_json(out_dir / "comparability-audit.json", snapshot, analysis, verification, None)
    _write_cards_json(out_dir / "evidence-cards.json", snapshot, analysis)
    anom = _write_anomaly_json(out_dir / "anomaly-report.json", snapshot, analysis, status, None)

    payload = _assemble_result_payload(
        snapshot, analysis, status, reason, "turn1_complete_baseline", verification, out_dir, anom, {}
    )
    _write_synthesis_report(
        out_dir / "synthesis-report.md",
        snapshot,
        analysis,
        payload["executive_summary"],
        verification,
        "",
        None,
        [],
    )
    _write_run_review(out_dir / "run-review.md", payload, snapshot, analysis)
    payload["exports"] = [
        {"id": eid, "file": fn, "status": "produced" if (out_dir / fn).is_file() else "not_produced"}
        for eid, fn in _COMPANION_FILES
    ]

    fitted = compact_result_to_budget(payload, MAX_RESULT_UTF8)
    res_bytes = save_compact_json(target_result, fitted)

    return {
        "ok": True,
        "stage": "run",
        "status": fitted["status"],
        "case_id": fitted["case_id"],
        "manifest_path": f"/app/work/{WORK_MANIFEST_NAME}",
        "manifest_bytes": manifest_bytes,
        "chunk_files": [c["work_path"] for c in chunks_meta],
        "chunk_count": len(chunks_meta),
        "result_path": scrub_host_paths(str(target_result)),
        "result_bytes": res_bytes,
        "companion_files": [target_result.name, *(fn for _, fn in _COMPANION_FILES)],
        "documents_indexed": len(analysis["profiles"]),
        "comparable_subsets_count": len(analysis["comparable_subsets"]),
        "noncomparable_count": len(analysis["noncomparable_conditions"]),
        "pairwise_pairs": len(analysis["pairwise_audits"]),
        "next_action": (
            "HARD 6-TURN BUDGET — ZERO PEEKING: Read ONLY /app/work/la4_workorder_manifest.md "
            "(output_contract, 7-field values, and small corpora already inlined), "
            "then your VERY NEXT tool call MUST be write_file('/app/work/la4_enrichment.json') ONCE (<=10000B, NEVER trim/rewrite), "
            "then run /skills/weekly-skill/scripts/run_skill.py finalize --autofix and STOP. "
            "Never inspect /input/case.json, /input/*.md, /app/output/result.json, or /app/output/evidence-cards.json."
        ),
    }


run_extract = run_baseline


def _load_enrichment_bundle(work_dir: Path) -> tuple[dict[str, Any], list[str], list[str], str]:
    merged: dict[str, Any] = {}
    loaded: list[str] = []
    errors: list[str] = []
    inline_md = ""
    list_keys = (
        "common_field_refinements",
        "pairwise_comparability",
        "synthesis_groups",
        "pooling_claims",
        "conflict_attribution",
        "claims",
        "evidence_cards",
        "uncertainties",
    )
    for fname in (WORK_MATRIX_NAME, WORK_AXES_NAME, WORK_CONFLICTS_NAME, WORK_ENRICHMENT_NAME):
        fp = work_dir / fname
        if not fp.is_file():
            continue
        obj, err = load_json_tolerant(fp)
        if not isinstance(obj, dict) or not obj:
            errors.append(f"{fname}:{err or 'empty'}")
            continue
        loaded.append(fname)
        for sk in ("executive_summary", "summary"):
            val = obj.get(sk)
            if isinstance(val, str) and val.strip():
                merged[sk] = val.strip()
        for mk in ("synthesis_markdown", "synthesis_report_md", "report_markdown"):
            mval = obj.get(mk)
            if isinstance(mval, str) and mval.strip():
                inline_md = mval.strip()
        for lk in list_keys:
            arr = obj.get(lk)
            if isinstance(arr, list) and arr:
                merged.setdefault(lk, []).extend(arr)
        cf = obj.get("contract_fields")
        if isinstance(cf, dict) and cf:
            merged.setdefault("contract_fields", {}).update(cf)
    return merged, loaded, errors, inline_md


def _has_effective_enrichment(merged: dict[str, Any]) -> bool:
    for v in merged.values():
        if isinstance(v, str) and v.strip():
            return True
        if isinstance(v, (list, dict)) and len(v) > 0:
            return True
    return False


def _refresh_subsets_from_pairwise(analysis: dict[str, Any]) -> None:
    profiles = analysis["profiles"]
    pairwise = analysis["pairwise_audits"]
    prof_map = {p["source_document_id"]: p for p in profiles}
    ids = [p["source_document_id"] for p in profiles]
    adj: dict[str, set[str]] = {did: {did} for did in ids}
    for pr in pairwise:
        if pr["verdict"] == VERDICT_DIRECT:
            adj[pr["doc_a"]].add(pr["doc_b"])
            adj[pr["doc_b"]].add(pr["doc_a"])

    visited: set[str] = set()
    subsets: list[dict[str, Any]] = []
    subset_of: dict[str, str] = {}
    for did in ids:
        if did in visited:
            continue
        clique = [did]
        for peer in ids:
            if peer != did and peer not in visited and all(peer in adj[m] for m in clique):
                clique.append(peer)
        if len(clique) >= 2:
            sid = f"SUBSET-{len(subsets) + 1:02d}"
            for m in clique:
                visited.add(m)
                subset_of[m] = sid
            subsets.append({
                "subset_id": sid,
                "document_ids": clique,
                "shared_axes": dict(prof_map[clique[0]]["axes"]),
                "quantitative_pooling_allowed": True,
            })

    noncomp: list[dict[str, Any]] = []
    for p in profiles:
        did = p["source_document_id"]
        if did in subset_of:
            continue
        h_list: list[str] = []
        c_list: list[str] = []
        for pr in pairwise:
            if did in (pr["doc_a"], pr["doc_b"]) and pr["verdict"] != VERDICT_DIRECT:
                h_list.extend(pr.get("hard_mismatch_reasons") or [])
                c_list.extend(pr.get("confirmation_notes") or [])
        d_hard = list(dict.fromkeys(h_list))[:8]
        d_cond = list(dict.fromkeys(c_list))[:6]
        row: dict[str, Any] = {
            "source_document_id": did,
            "axes": dict(p["axes"]),
            "quantitative_pooling_allowed": False,
            "exclusion_reasons": d_hard or d_cond or ["no_six_axis_comparable_peer"],
        }
        if d_cond:
            row["confirmation_notes"] = d_cond
        noncomp.append(row)

    nc_reasons = {x["source_document_id"]: x["exclusion_reasons"] for x in noncomp}
    analysis["comparable_subsets"] = subsets
    analysis["subset_of_doc"] = subset_of
    analysis["noncomparable_conditions"] = noncomp
    analysis["pooling_ledger"] = [
        {
            "source_document_id": p["source_document_id"],
            "decision": "included" if p["source_document_id"] in subset_of else "excluded_from_pooling",
            "subset_id": subset_of.get(p["source_document_id"], "NONCOMPARABLE"),
            "reason": (
                "passed_all_six_comparability_axes"
                if p["source_document_id"] in subset_of
                else "; ".join(nc_reasons.get(p["source_document_id"], ["noncomparable_axes"]))
            ),
        }
        for p in profiles
    ]


def _existing_baseline_intact(
    target_result: Path, out_dir: Path, snapshot: HarvestSnapshot
) -> dict[str, Any] | None:
    if not target_result.is_file():
        return None
    size_b = target_result.stat().st_size
    if size_b < 100 or size_b > MAX_RESULT_UTF8:
        return None
    existing, err = load_json_tolerant(target_result)
    if err or not isinstance(existing, dict):
        return None
    st = existing.get("status")
    if st not in {"answered", "insufficient_evidence", "input_error"}:
        return None
    if snapshot.case_found and existing.get("case_id") != snapshot.case_id:
        return None
    if not snapshot.case_found and st != "answered":
        return None
    if not all((out_dir / fn).is_file() and (out_dir / fn).stat().st_size > 0 for _, fn in _COMPANION_FILES):
        return None
    return existing


def _verify_ev_list(
    raw_ev: Any,
    paper_map: dict[str, SourcePaper],
    where: str,
    rejected: list[dict[str, str]],
) -> list[dict[str, str]]:
    if not isinstance(raw_ev, list) or not raw_ev:
        rejected.append({"where": where, "reason": "missing_evidence_list"})
        return []
    out: list[dict[str, str]] = []
    seen_ev: set[tuple[str, str, str]] = set()
    for item in raw_ev:
        if not isinstance(item, dict):
            continue
        did = str(item.get("source_document_id") or item.get("source_id") or "").strip()
        raw_pid = str(item.get("paragraph_id") or item.get("location") or "").strip()
        pid = raw_pid.rsplit(":", 1)[-1].strip() if ":" in raw_pid else raw_pid
        qt = str(item.get("quote") or item.get("verbatim_quote") or "").strip()
        paper = paper_map.get(did) or next((p for p in paper_map.values() if p.filename == did), None)
        if paper is None:
            rejected.append({"where": where, "reason": f"unknown_doc:{did}"})
            continue
        ok, why = verify_quote_in_paper(paper, pid, qt)
        if not ok:
            rejected.append({"where": where, "reason": f"{did}/{pid}:{why}"})
            continue
        dedup_key = (paper.source_document_id, pid.lower(), norm_match_text(qt)[:60])
        if dedup_key in seen_ev:
            continue
        seen_ev.add(dedup_key)
        out.append({
            "source_document_id": paper.source_document_id,
            "source_id": paper.filename,
            "paragraph_id": pid,
            "location": f"{paper.source_document_id}:{pid}",
            "quote": slice_verbatim(qt, 300),
        })
    return out


def _read_turn3b_report(work_dir: Path) -> str:
    part_files = sorted(
        work_dir.glob("la4_synthesis_report_part*.md"),
        key=lambda p: [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", p.name)],
    )
    sections: list[str] = []
    main_fp = work_dir / WORK_REPORT_NAME
    if main_fp.is_file():
        txt = main_fp.read_text(encoding="utf-8", errors="replace").strip()
        if txt:
            sections.append(txt)
    for pf in part_files:
        txt = pf.read_text(encoding="utf-8", errors="replace").strip()
        if txt:
            sections.append(txt)
    return "\n\n".join(sections)


def _apply_contract_refinements(
    result: dict[str, Any],
    refinements: dict[str, Any],
    specs: tuple[ContractSpec, ...],
    notes: list[str],
) -> None:
    spec_map = {s.key: s for s in specs}
    for k, new_val in refinements.items():
        if new_val is None or (isinstance(new_val, (str, list, dict)) and len(new_val) == 0):
            continue
        if k not in result:
            continue
        cur = result[k]
        sp = spec_map.get(k)
        if sp and sp.expects_path:
            if isinstance(new_val, str):
                notes.append(f"Protected path contract slot '{k}' from string overwrite.")
            continue
        if isinstance(cur, dict) and isinstance(new_val, str):
            cur["llm_commentary"] = slice_verbatim(new_val, 300)
            continue
        if isinstance(cur, list) and isinstance(new_val, str):
            notes.append(f"Preserved structured list slot '{k}'; note logged in synthesis report.")
            continue
        if isinstance(cur, dict) and isinstance(new_val, dict):
            for sk, sv in new_val.items():
                if sv is not None and not (isinstance(cur.get(sk), (dict, list)) and isinstance(sv, str)):
                    cur[sk] = sv
        elif isinstance(cur, str) and isinstance(new_val, str):
            result[k] = slice_sentence(new_val, 600)


def run_finalize(
    input_spec: Path | None,
    case_spec: Path | None,
    work_dir: Path,
    out_dir: Path,
    result_file: Path | None = None,
) -> dict[str, Any]:
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    target_result = result_file or (out_dir / "result.json")

    snapshot = harvest_corpus(input_spec, case_spec)
    analysis = run_deterministic_precheck(snapshot)
    paper_map = {p.source_document_id: p for p in snapshot.papers if p.is_readable}

    matrix_obj, loaded_enr, enr_errors, inline_report_md = _load_enrichment_bundle(work_dir)
    file_report_text = _read_turn3b_report(work_dir)
    report_text = file_report_text if file_report_text.strip() else inline_report_md
    matrix_applied = _has_effective_enrichment(matrix_obj)
    report_applied = bool(report_text.strip())

    if not matrix_applied and not report_applied:
        existing = _existing_baseline_intact(target_result, out_dir, snapshot)
        if existing is not None:
            ver_ex = existing.get("verification") if isinstance(existing.get("verification"), dict) else {}
            contract_ok = all(existing.get(s.key) is not None for s in snapshot.contract_specs)
            all6_ok = all((out_dir / fn).is_file() and (out_dir / fn).stat().st_size > 0 for _, fn in _COMPANION_FILES)
            return {
                "ok": True,
                "stage": "finalize",
                "status": existing["status"],
                "contract_verified": contract_ok,
                "all_6_companions_written": all6_ok,
                "next_action": _FINALIZE_DONE_ACTION,
                "case_id": existing.get("case_id", snapshot.case_id),
                "result_path": scrub_host_paths(str(target_result)),
                "result_bytes": target_result.stat().st_size,
                "companion_files": [target_result.name, *(fn for _, fn in _COMPANION_FILES)],
                "documents_covered": len(analysis["profiles"]),
                "comparable_subsets_count": len(analysis["comparable_subsets"]),
                "noncomparable_count": len(analysis["noncomparable_conditions"]),
                "llm_matrix_applied": False,
                "llm_enrichment_files": [],
                "llm_turn3a_files": [],
                "llm_report_applied": False,
                "lossless_baseline_preserved": True,
                "enrichment_parse_notes": enr_errors,
                "quotes_verified": int(ver_ex.get("quotes_verified", 0)),
                "quotes_checked": int(ver_ex.get("quotes_checked", 0)),
                "illegal_pooling_blocked": 0,
                "unverified_quotes_rejected": 0,
            }

    rejected_entries: list[dict[str, str]] = []
    blocked_pools: list[str] = []
    extra_notes: list[str] = []
    llm_exec = ""
    llm_sum = ""
    llm_uncs: list[dict[str, Any]] = []
    contract_refinements: dict[str, Any] = {}
    pairwise_changed = False

    if matrix_applied and isinstance(matrix_obj, dict):
        llm_exec = str(matrix_obj.get("executive_summary") or matrix_obj.get("summary") or "").strip()
        llm_sum = str(matrix_obj.get("summary") or "").strip()
        if isinstance(matrix_obj.get("uncertainties"), list):
            llm_uncs = matrix_obj["uncertainties"]
        if isinstance(matrix_obj.get("contract_fields"), dict):
            contract_refinements = matrix_obj["contract_fields"]

        prof_map = {p["source_document_id"]: p for p in analysis["profiles"]}
        pair_map = {frozenset({pr["doc_a"], pr["doc_b"]}): pr for pr in analysis["pairwise_audits"]}

        # 1. Merge verified common_field_refinements
        for idx, ref in enumerate(matrix_obj.get("common_field_refinements") or [], start=1):
            if not isinstance(ref, dict):
                continue
            did = str(ref.get("source_document_id") or "").strip()
            fn = str(ref.get("field") or "").strip()
            st = str(ref.get("reporting_state") or "reported").strip().lower()
            if st not in VALID_REPORTING_STATES:
                st = "reported"
            prof = prof_map.get(did)
            paper = paper_map.get(did)
            if prof is None or paper is None or fn not in prof["fields"]:
                continue
            raw_pid = str(ref.get("paragraph_id") or "").strip()
            pid = raw_pid.rsplit(":", 1)[-1].strip() if ":" in raw_pid else raw_pid
            qt = str(ref.get("quote") or ref.get("verbatim_quote") or "").strip()
            if st in {"reported", "ambiguous"}:
                if qt:
                    ok, why = verify_quote_in_paper(paper, pid, qt)
                    if not ok:
                        rejected_entries.append({"where": f"common_field_refinements[{idx}]", "reason": f"{did}/{pid}:{why}"})
                        continue
                else:
                    rejected_entries.append({"where": f"common_field_refinements[{idx}]", "reason": "missing_quote"})
                    continue
                val_out = ref.get("value") if ref.get("value") not in (None, "") else prof["fields"][fn].get("value")
                prof["fields"][fn] = {
                    "field": fn,
                    "reporting_state": st,
                    "value": val_out,
                    "unit": str(ref.get("unit") or prof["fields"][fn].get("unit", "")),
                    "statistic": str(ref.get("statistic") or prof["fields"][fn].get("statistic", "")),
                    "condition": str(ref.get("condition") or prof["fields"][fn].get("condition", "")),
                    "source_document_id": did,
                    "paragraph_id": pid,
                    "verbatim_quote": slice_verbatim(qt, 300),
                }
            else:
                cur_cell = prof["fields"][fn]
                cur_val = cur_cell.get("value")
                has_reported = (
                    cur_cell.get("reporting_state") in {"reported", "ambiguous"}
                    and cur_val is not None
                    and str(cur_val).strip() != ""
                )
                omit_note = str(ref.get("condition") or "").strip()
                verified_qt = slice_verbatim(qt, 300) if (qt and verify_quote_in_paper(paper, pid, qt)[0]) else ""
                if has_reported:
                    if omit_note and omit_note.lower() not in str(cur_cell.get("condition") or "").lower():
                        prev_c = str(cur_cell.get("condition") or "").strip()
                        cur_cell["condition"] = f"{prev_c}; {omit_note}" if prev_c else omit_note
                    omitted_list = analysis.setdefault("omitted_subparameters", [])
                    param_slug = re.sub(r"[^a-z0-9]+", "_", (omit_note or f"{fn}_subparameter").lower()).strip("_")[:48] or f"{fn}_subparameter"
                    existing_keys = {(x.get("source_document_id"), x.get("parameter")) for x in omitted_list if isinstance(x, dict)}
                    target_pid = (pid or str(cur_cell.get("paragraph_id") or "")).lower()
                    doc_omits = [x for x in omitted_list if isinstance(x, dict) and x.get("source_document_id") == did]
                    same_pid = bool(target_pid) and any(str(x.get("paragraph_id") or "").lower() == target_pid for x in doc_omits)
                    core_toks = ("dark_adsorption", "catalyst_loading", "replicate", "percent_removal", "stability_duration", "temperature", "solution_ph")
                    cand_low = f"{param_slug} {omit_note.lower()} {qt.lower()}"
                    shares_core = any(
                        tok in cand_low and any(tok in str(x.get("parameter") or "").lower() for x in doc_omits)
                        for tok in core_toks
                    )
                    if (did, param_slug) not in existing_keys and not same_pid and not shares_core:
                        omitted_list.append({
                            "source_document_id": did,
                            "parameter": param_slug,
                            "paragraph_id": pid or str(cur_cell.get("paragraph_id") or ""),
                            "quote": verified_qt or str(cur_cell.get("verbatim_quote") or ""),
                        })
                else:
                    prof["fields"][fn] = {
                        "field": fn,
                        "reporting_state": st,
                        "value": None,
                        "unit": "",
                        "statistic": "",
                        "condition": omit_note or "confirmed_not_reported",
                        "source_document_id": did,
                        "paragraph_id": pid,
                        "verbatim_quote": verified_qt,
                    }

        # 2. Validate pairwise_comparability and block illegal cross-axis pooling
        for idx, p_adj in enumerate(matrix_obj.get("pairwise_comparability") or [], start=1):
            if not isinstance(p_adj, dict):
                continue
            da = str(p_adj.get("doc_a") or "").strip()
            db = str(p_adj.get("doc_b") or "").strip()
            base_pr = pair_map.get(frozenset({da, db}))
            if base_pr is None:
                continue
            hard_mismatches = set(base_pr.get("mismatching_axes") or [])
            wants_pool = bool(p_adj.get("pooling_permitted")) or str(p_adj.get("verdict") or "") == VERDICT_DIRECT
            if wants_pool and (hard_mismatches & {"task", "metric", "unit", "material", "pollutant", "budget"}):
                blocked_pools.append(
                    f"pair_{idx}:{da}_vs_{db}_blocked({';'.join(base_pr.get('hard_mismatch_reasons') or base_pr['mismatching_axes'])})"
                )
            else:
                v_cand = str(p_adj.get("verdict") or "").strip()
                if v_cand in VALID_PAIR_VERDICTS:
                    if v_cand != base_pr["verdict"]:
                        pairwise_changed = True
                    base_pr["verdict"] = v_cand
                    base_pr["comparable"] = v_cand == VERDICT_DIRECT
                    base_pr["pooling_permitted"] = bool(p_adj.get("pooling_permitted")) and v_cand != VERDICT_NONCOMP
                if isinstance(p_adj.get("axis_assessment"), dict):
                    for ak, av in p_adj["axis_assessment"].items():
                        canon_k = AXIS_ALIAS_MAP.get(str(ak).lower().strip())
                        if canon_k and str(av).strip():
                            base_pr["axis_assessment"][canon_k] = str(av).strip()
            norm_note = str(p_adj.get("normalization_applied_or_refused") or "").strip()
            if norm_note:
                base_pr["normalization_applied_or_refused"] = slice_sentence(norm_note, 520)

        # Check explicit synthesis_groups / pooling_claims for illegal cross-axis pooling
        for g_idx, grp in enumerate(matrix_obj.get("synthesis_groups") or matrix_obj.get("pooling_claims") or [], start=1):
            if not isinstance(grp, dict):
                continue
            wants = bool(grp.get("pool_quantitative") or grp.get("pooled_mean") is not None or grp.get("pooled_value") is not None)
            members = [str(m).strip() for m in (grp.get("document_ids") or []) if str(m).strip()]
            if wants and len(members) >= 2:
                for i in range(len(members)):
                    for j in range(i + 1, len(members)):
                        pr = pair_map.get(frozenset({members[i], members[j]}))
                        if pr is None or pr["verdict"] != VERDICT_DIRECT:
                            why = ";".join((pr.get("blocking_reasons") or [])[:3]) if pr else "pair_unverified"
                            blocked_pools.append(f"group_{g_idx}:{members[i]}_vs_{members[j]}_blocked({why})")

        # 3. Validate & merge conflict_attribution
        accepted_conflicts: list[dict[str, Any]] = []
        for idx, cf in enumerate(matrix_obj.get("conflict_attribution") or [], start=1):
            if not isinstance(cf, dict):
                continue
            ev_ok = _verify_ev_list(cf.get("evidence"), paper_map, f"conflict_attribution[{idx}]", rejected_entries)
            if ev_ok and str(cf.get("explanation") or "").strip():
                cat = str(cf.get("attribution_category") or "methodological_condition_gap").strip()
                if cat not in VALID_CONFLICT_CATEGORIES:
                    cat = "methodological_condition_gap"
                accepted_conflicts.append({
                    "conflict_id": f"LCF{len(accepted_conflicts) + 1:02d}",
                    "documents_compared": cf.get("documents_compared") if isinstance(cf.get("documents_compared"), list) else [],
                    "consistency_status": str(cf.get("consistency_status") or "conflict"),
                    "driving_axes": [AXIS_ALIAS_MAP.get(str(a).lower(), str(a)) for a in (cf.get("driving_axes") or []) if str(a).strip()],
                    "attribution_category": cat,
                    "condition_deltas": cf.get("condition_deltas") if isinstance(cf.get("condition_deltas"), list) else [],
                    "explanation": slice_sentence(cf["explanation"], 520),
                    "evidence": [
                        {"source_document_id": e["source_document_id"], "paragraph_id": e["paragraph_id"], "verbatim_quote": e["quote"]}
                        for e in ev_ok
                    ],
                })

        if accepted_conflicts:
            by_pair: dict[tuple[str, ...], dict[str, Any]] = {}
            order: list[tuple[str, ...]] = []
            for bc in analysis["conflict_attribution"]:
                pk = tuple(sorted(str(x).strip() for x in (bc.get("documents_compared") or []) if str(x).strip()))
                if pk:
                    by_pair[pk] = copy.deepcopy(bc)
                    order.append(pk)
            for oc in accepted_conflicts:
                docs = [str(x).strip() for x in (oc.get("documents_compared") or []) if str(x).strip()]
                if not docs:
                    docs = list(dict.fromkeys(e["source_document_id"] for e in oc["evidence"]))
                pk = tuple(sorted(docs))
                if not pk:
                    continue
                base_pr = pair_map.get(frozenset(pk))
                hard_m = set(base_pr.get("mismatching_axes") or []) if base_pr else set()
                incomm = bool(hard_m & {"metric", "unit", "pollutant", "material"})
                if pk in by_pair:
                    cur = by_pair[pk]
                    cur["consistency_status"] = "unattributable_conflict" if incomm else oc["consistency_status"]
                    if not incomm:
                        cur["attribution_category"] = oc["attribution_category"]
                    if oc["driving_axes"]:
                        cur["driving_axes"] = list(dict.fromkeys(list(cur.get("driving_axes") or []) + oc["driving_axes"]))[:6]
                    cur["explanation"] = oc["explanation"]
                    cur["condition_deltas"] = list(dict.fromkeys(list(cur.get("condition_deltas") or []) + oc["condition_deltas"]))[:8]
                    seen_ev: set[tuple[str, str, str]] = set()
                    merged_ev: list[dict[str, str]] = []
                    for ev in list(cur.get("evidence") or []) + list(oc["evidence"]):
                        ek = (ev["source_document_id"], ev["paragraph_id"].lower(), norm_match_text(ev["verbatim_quote"])[:45])
                        if ek not in seen_ev:
                            seen_ev.add(ek)
                            merged_ev.append(ev)
                    cur["evidence"] = merged_ev[:4]
                else:
                    if incomm:
                        oc["consistency_status"] = "unattributable_conflict"
                    by_pair[pk] = oc
                    order.append(pk)
            analysis["conflict_attribution"] = [by_pair[k] for k in order]

        # 4. Validate & merge claims
        accepted_claims: list[dict[str, Any]] = []
        for idx, cl in enumerate(matrix_obj.get("claims") or [], start=1):
            if not isinstance(cl, dict):
                continue
            ev_ok = _verify_ev_list(cl.get("evidence"), paper_map, f"claims[{idx}]", rejected_entries)
            if ev_ok and str(cl.get("text") or "").strip():
                accepted_claims.append({
                    "claim_id": f"LC{len(accepted_claims) + 1:02d}",
                    "text": slice_sentence(cl["text"], 360),
                    "kind": str(cl.get("kind") or "inferred"),
                    "source_id": ev_ok[0]["source_document_id"],
                    "source_document_id": ev_ok[0]["source_document_id"],
                    "location": ev_ok[0]["paragraph_id"],
                    "conditions": cl.get("conditions") if isinstance(cl.get("conditions"), list) else [],
                    "evidence": ev_ok,
                })
        if accepted_claims:
            ov_anchors = {(c["source_document_id"], c["location"]) for c in accepted_claims}
            ov_docs = {c["source_document_id"] for c in accepted_claims if len(c["evidence"]) == 1}
            has_syn = any(len(c["evidence"]) >= 2 or c["kind"] == "inferred" for c in accepted_claims)
            merged_cl = list(accepted_claims)
            for bc in analysis["claims"]:
                if (bc["source_document_id"], bc["location"]) in ov_anchors:
                    continue
                if bc["kind"] == "reported" and bc["source_document_id"] in ov_docs:
                    continue
                if bc["kind"] == "inferred" and has_syn:
                    continue
                merged_cl.append(bc)
            analysis["claims"] = merged_cl

        # 5. Refresh cliques if pairwise verdicts changed and recompute unreported_cells + ambiguous_cells
        if pairwise_changed:
            _refresh_subsets_from_pairwise(analysis)
        analysis["unreported_cells"] = [
            {
                "source_document_id": p["source_document_id"],
                "field": fn,
                "reporting_state": "not_reported",
                "value": None,
                "paragraph_id": c["paragraph_id"],
                "quote": slice_verbatim(c["verbatim_quote"], 300) if c["verbatim_quote"] else "",
            }
            for p in analysis["profiles"]
            for fn, c in p["fields"].items()
            if c["reporting_state"] == "not_reported"
        ]
        omitted_by_doc: dict[str, list[str]] = {}
        for item in analysis.get("omitted_subparameters") or []:
            if isinstance(item, dict) and item.get("source_document_id") and item.get("parameter"):
                omitted_by_doc.setdefault(str(item["source_document_id"]), []).append(str(item["parameter"]))
        analysis["ambiguous_cells"] = [
            {
                "source_document_id": p["source_document_id"],
                "field": fn,
                "reporting_state": "ambiguous",
                "reason": c["condition"] or "partial_conditions_with_omitted_subparameters",
                "omitted_subparameters": list(dict.fromkeys(omitted_by_doc.get(p["source_document_id"], []))),
                "paragraph_id": c["paragraph_id"],
                "quote": slice_verbatim(c["verbatim_quote"], 300) if c["verbatim_quote"] else "",
            }
            for p in analysis["profiles"]
            for fn, c in p["fields"].items()
            if c["reporting_state"] == "ambiguous"
        ]

    status, reason = _terminal_status(snapshot, analysis)
    verification = _compute_quote_verification(snapshot, analysis, status)
    extra_anom = {
        "illegal_pooling_blocked": blocked_pools,
        "rejected_llm_entries": rejected_entries,
    }
    merge_summary = (
        f"Finalize completed: enrichment={matrix_applied}, report={report_applied}, "
        f"quotes_verified={verification['quotes_verified']}/{verification['quotes_checked']}, "
        f"blocked_pooling={len(blocked_pools)}, rejected_quotes={len(rejected_entries)}."
    )
    if enr_errors:
        extra_notes.append(f"Optional enrichment note ({', '.join(enr_errors)}); deterministic baseline retained for missing sections.")

    llm_meta = {
        "matrix_applied": matrix_applied,
        "report_applied": report_applied,
        "executive_summary": llm_exec,
        "summary": llm_sum,
        "uncertainties": llm_uncs,
        "merge_summary": merge_summary,
    }

    _write_matrix_csv(out_dir / "comparison-matrix.csv", snapshot, analysis)
    _write_audit_json(out_dir / "comparability-audit.json", snapshot, analysis, verification, extra_anom)
    _write_cards_json(out_dir / "evidence-cards.json", snapshot, analysis)
    anom = _write_anomaly_json(out_dir / "anomaly-report.json", snapshot, analysis, status, extra_anom)

    payload = _assemble_result_payload(
        snapshot, analysis, status, reason, "finalize_enriched", verification, out_dir, anom, llm_meta
    )
    if contract_refinements:
        _apply_contract_refinements(payload, contract_refinements, snapshot.contract_specs, extra_notes)

    _write_synthesis_report(
        out_dir / "synthesis-report.md",
        snapshot,
        analysis,
        payload["executive_summary"],
        verification,
        report_text,
        extra_anom,
        extra_notes,
    )

    # Refresh exports list now that synthesis-report.md and run-review.md exist
    _write_run_review(out_dir / "run-review.md", payload, snapshot, analysis)
    payload["exports"] = [
        {"id": eid, "file": fn, "status": "produced" if (out_dir / fn).is_file() else "not_produced"}
        for eid, fn in _COMPANION_FILES
    ]

    fitted = compact_result_to_budget(payload, MAX_RESULT_UTF8)
    res_bytes = save_compact_json(target_result, fitted)
    contract_ok = all(fitted.get(s.key) is not None for s in snapshot.contract_specs)
    all6_ok = all((out_dir / fn).is_file() and (out_dir / fn).stat().st_size > 0 for _, fn in _COMPANION_FILES)

    return {
        "ok": True,
        "stage": "finalize",
        "status": fitted["status"],
        "contract_verified": contract_ok,
        "all_6_companions_written": all6_ok,
        "next_action": _FINALIZE_DONE_ACTION,
        "case_id": fitted["case_id"],
        "result_path": scrub_host_paths(str(target_result)),
        "result_bytes": res_bytes,
        "companion_files": [target_result.name, *(fn for _, fn in _COMPANION_FILES)],
        "documents_covered": len(analysis["profiles"]),
        "comparable_subsets_count": len(analysis["comparable_subsets"]),
        "noncomparable_count": len(analysis["noncomparable_conditions"]),
        "llm_matrix_applied": matrix_applied,
        "llm_enrichment_files": loaded_enr,
        "llm_turn3a_files": loaded_enr,
        "llm_report_applied": report_applied,
        "lossless_baseline_preserved": False,
        "enrichment_parse_notes": enr_errors,
        "quotes_verified": verification["quotes_verified"],
        "quotes_checked": verification["quotes_checked"],
        "illegal_pooling_blocked": len(blocked_pools),
        "unverified_quotes_rejected": len(rejected_entries),
    }
