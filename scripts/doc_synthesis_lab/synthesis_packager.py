"""Lossless agent-JSON deep merger, dynamic contract adapter, canonical exporter and <=19.5KB compactor."""

from __future__ import annotations

import copy
import csv
import io
import itertools
import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .corpus_loader import LoadedCorpus, VerbatimAnchorIndex
from .schema_models import (
    COMMON_FIELD_SPECS,
    ContractFieldSpec,
    ReportingState,
    RunStatus,
    SynthesisBundle,
    UncertaintyNote,
    cut_raw_prefix_word_boundary,
    cut_word_boundary,
    normalize_run_status,
)
from .table_and_field_auditor import ResultSelfChecker

QUOTE_KEYS: frozenset[str] = frozenset({
    "quote", "verbatim_quote", "source_quote", "evidence_quote", "excerpt",
})

RESULT_BYTE_LIMIT = 19500

CANONICAL_ROLE_FILENAMES: dict[str, str] = {
    "matrix": "comparison-matrix.json",
    "audit": "comparability-audit.json",
    "cards": "evidence-cards.json",
    "conflicts": "conflict-analysis.json",
    "report": "synthesis-report.md",
    "uncertainties": "anomaly-report.json",
    "review": "run-review.md",
}

# Order-sensitive runtime contract semantic classifier (most specific patterns first!)
CONTRACT_ROLE_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("provenance_and_changes", "render_and_version_log"), "change_log"),
    (("editable_source",), "editable_sources"),
    (("page_evidence_map", "evidence_map", "content_map"), "evidence_map"),
    (("compliance_check", "export_check"), "compliance_checks"),
    (("unanswered_parts", "unanswered"), "unanswered"),
    (("status_reason",), "status_reason"),
    (("answer_status",), "status"),
    (("case_identifiers",), "case_id"),
    (("target_field",), "target_fields"),
    (("matrix", "comparison_table", "comparison_field"), "matrix"),
    (("comparab", "audit", "alignment", "subset", "pooling"), "audit"),
    (("card",), "cards"),
    (("conflict", "discrepanc", "contradict"), "conflicts"),
    (("exception", "uncertain", "limit", "open_question", "human_review", "gap", "missing", "anomaly"), "uncertainties"),
    (("export",), "exports"),
    (("evidence", "anchor", "locator", "provenance", "source_map", "sources"), "evidence"),
    (("source",), "source"),
    (("citation", "reference", "bibliograph"), "references"),
    (("claim", "assertion", "conclusion", "finding"), "claims"),
    (("answer", "qa", "response"), "answers"),
    (("question",), "questions"),
    (("report", "synthes", "deliverable", "narrative", "manuscript", "draft", "outline"), "report"),
    (("preserved", "retained", "unchanged", "kept"), "preserved"),
    (("coverage", "scope", "read_scope"), "coverage"),
    (("quality", "metric", "score"), "quality"),
    (("change", "modification", "history", "log"), "change_log"),
    (("table", "data"), "tables"),
    (("figure", "image", "caption"), "figures"),
    (("glossary", "term"), "glossary"),
    (("metadata", "publication_info"), "metadata"),
    (("result", "summary", "abstract", "overview"), "result_overview"),
)


def deep_merge_lossless(base: Any, override: Any) -> Any:
    """Recursively merge agent-authored dicts onto baseline without clobbering populated dicts."""
    if override is None:
        return copy.deepcopy(base)
    if isinstance(base, dict) and isinstance(override, dict):
        merged = copy.deepcopy(base)
        for key, val in override.items():
            if val is None:
                continue
            if isinstance(val, str) and not val.strip():
                continue
            if isinstance(val, (list, dict)) and len(val) == 0 and key in merged and merged[key]:
                continue
            if key in merged and isinstance(merged[key], dict) and isinstance(val, dict):
                merged[key] = deep_merge_lossless(merged[key], val)
            else:
                merged[key] = copy.deepcopy(val)
        return merged
    if isinstance(override, str) and not override.strip():
        return copy.deepcopy(base)
    if isinstance(override, list) and not override and base:
        return copy.deepcopy(base)
    return copy.deepcopy(override)


@dataclass(slots=True)
class AgentMergeSummary:
    adopted: bool = False
    source_path: str = ""
    verified_quotes: int = 0
    snapped_quotes: int = 0
    rejected_quotes: int = 0
    rejected_details: list[dict[str, Any]] = field(default_factory=list)
    illegal_pooling_alerts: list[dict[str, Any]] = field(default_factory=list)
    adopted_claims: list[dict[str, Any]] = field(default_factory=list)
    adopted_answers: list[dict[str, Any]] = field(default_factory=list)
    adopted_contract_fields: dict[str, Any] = field(default_factory=dict)
    adopted_deliverable: str = ""
    adopted_summary: str = ""
    adopted_uncertainties: list[dict[str, Any]] = field(default_factory=list)
    extra_sections: dict[str, Any] = field(default_factory=dict)


class AgentSynthesisMerger:
    """Loads, verifies (>=0.85 verbatim quote snap + illegal-pooling guard) and adopts agent synthesis JSON."""

    def __init__(self, anchor_index: VerbatimAnchorIndex, min_match: float = 0.85) -> None:
        self._anchors = anchor_index
        self._min_match = min_match

    def discover_and_adopt(
        self,
        bundle: SynthesisBundle,
        agent_json_path: Path | None = None,
        work_dir: Path | None = None,
    ) -> AgentMergeSummary:
        target = self._resolve_agent_file(agent_json_path, work_dir)
        if target is None or not target.is_file():
            return AgentMergeSummary()

        try:
            raw = json.loads(target.read_text(encoding="utf-8-sig"))
        except Exception as exc:
            bundle.uncertainties.append(
                UncertaintyNote(
                    kind="agent_json_parse_error",
                    item=target.name,
                    detail=f"Failed to parse agent JSON ({type(exc).__name__}: {exc})",
                    resolution="Fell back to deterministic synthesis bundle",
                )
            )
            return AgentMergeSummary(source_path=str(target))

        if not isinstance(raw, dict):
            return AgentMergeSummary(source_path=str(target))

        agent_cid = str(raw.get("case_id") or "").strip()
        if agent_cid and bundle.case_id and bundle.case_id != "unknown-case" and agent_cid != bundle.case_id:
            if not agent_cid.startswith("<"):
                bundle.uncertainties.append(
                    UncertaintyNote(
                        kind="agent_case_id_mismatch",
                        item=target.name,
                        detail=f"Agent JSON case_id '{agent_cid}' differs from case.json '{bundle.case_id}'",
                        resolution="Ignored mismatched agent file to protect cross-case integrity",
                    )
                )
                return AgentMergeSummary(source_path=str(target))

        summary = AgentMergeSummary(adopted=True, source_path=target.name)
        verified_copy = copy.deepcopy(raw)
        self._verify_quotes_recursive(verified_copy, summary)
        self._audit_agent_pooling_claims(verified_copy, bundle, summary)

        if isinstance(verified_copy.get("summary"), str) and verified_copy["summary"].strip():
            summary.adopted_summary = verified_copy["summary"].strip()
        if isinstance(verified_copy.get("deliverable"), str) and verified_copy["deliverable"].strip():
            summary.adopted_deliverable = verified_copy["deliverable"].strip()
        if isinstance(verified_copy.get("claims"), list):
            summary.adopted_claims = [c for c in verified_copy["claims"] if isinstance(c, dict)]
        if isinstance(verified_copy.get("answers"), list):
            summary.adopted_answers = [a for a in verified_copy["answers"] if isinstance(a, dict)]
        if isinstance(verified_copy.get("contract_fields"), dict):
            summary.adopted_contract_fields = verified_copy["contract_fields"]
        if isinstance(verified_copy.get("uncertainties"), list):
            summary.adopted_uncertainties = [u for u in verified_copy["uncertainties"] if isinstance(u, dict)]

        for extra_k in ("comparison_matrix", "comparability_audit", "conflict_analysis", "evidence_cards", "synthesis"):
            if extra_k in verified_copy and verified_copy[extra_k]:
                summary.extra_sections[extra_k] = verified_copy[extra_k]

        if summary.rejected_quotes > 0:
            bundle.uncertainties.append(
                UncertaintyNote(
                    kind="unverified_agent_quote",
                    item=target.name,
                    detail=f"{summary.rejected_quotes} agent quote(s) fell below {self._min_match:.2f} verbatim match threshold",
                    resolution="Flagged unverified quotes transparently without silently substituting unrelated text",
                )
            )
        if summary.illegal_pooling_alerts:
            for alert in summary.illegal_pooling_alerts:
                bundle.uncertainties.append(
                    UncertaintyNote(
                        kind="illegal_pooling_blocked",
                        item=str(alert.get("subset_label") or "agent_synthesis_group"),
                        detail=str(alert.get("detail") or "Agent attempted quantitative pooling across noncomparable documents"),
                        resolution="Blocked illegal pooling and retained deterministic 6-axis noncomparable boundary",
                        documents=list(alert.get("blocked_pair") or []),
                    )
                )
        return summary

    @staticmethod
    def _audit_agent_pooling_claims(
        payload: dict[str, Any],
        bundle: SynthesisBundle,
        summary: AgentMergeSummary,
    ) -> None:
        blocked_pairs: dict[frozenset[str], list[str]] = {
            frozenset((a.doc_a, a.doc_b)): list(a.blocking_axes or a.caution_axes)
            for a in bundle.pair_audits
            if not a.allow_quantitative_pooling
        }
        if not blocked_pairs:
            return
        groups = payload.get("synthesis_groups") or payload.get("pooled_subsets")
        if not isinstance(groups, list):
            return
        for grp in groups:
            if not isinstance(grp, dict):
                continue
            wants_pool = grp.get("pool_quantitative")
            if wants_pool is False:
                continue
            doc_ids = [str(d).strip() for d in (grp.get("document_ids") or grp.get("documents") or []) if str(d).strip()]
            for da, db in itertools.combinations(doc_ids, 2):
                pair_key = frozenset((da, db))
                if pair_key in blocked_pairs:
                    summary.illegal_pooling_alerts.append({
                        "subset_label": str(grp.get("subset_label") or grp.get("subset_id") or "pooled_group"),
                        "blocked_pair": [da, db],
                        "divergent_axes": blocked_pairs[pair_key],
                        "detail": (
                            f"Quantitative pooling of {da} and {db} violates 6-axis comparability gate on "
                            f"{', '.join(blocked_pairs[pair_key])}"
                        ),
                    })

    @staticmethod
    def _resolve_agent_file(explicit: Path | None, work_dir: Path | None) -> Path | None:
        if explicit is not None:
            return explicit
        if work_dir is not None and work_dir.is_dir():
            for candidate in ("agent_synthesis.json", "agent_judgement.json"):
                fp = work_dir / candidate
                if fp.is_file():
                    return fp
        return None

    def _verify_quotes_recursive(self, node: Any, stats: AgentMergeSummary) -> None:
        match node:
            case dict() as mapping:
                doc_hint = str(mapping.get("source_document_id") or mapping.get("source_id") or "")
                pid_hint = str(mapping.get("paragraph_id") or mapping.get("location") or "")
                for key in list(mapping.keys()):
                    val = mapping[key]
                    if key.lower() in QUOTE_KEYS and isinstance(val, str) and len(val.strip()) >= 6:
                        span = self._anchors.verify_and_snap(val, doc_hint=doc_hint, pid_hint=pid_hint, min_score=self._min_match)
                        if span.verified:
                            stats.verified_quotes += 1
                            if span.verbatim_quote != val:
                                mapping[key] = span.verbatim_quote
                                stats.snapped_quotes += 1
                            mapping["verified"] = True
                            mapping["match_score"] = round(span.match_score, 3)
                            if span.paragraph_id:
                                mapping["paragraph_id"] = span.paragraph_id
                            if span.source_document_id:
                                mapping["source_document_id"] = span.source_document_id
                                if "source_id" in mapping:
                                    mapping["source_id"] = span.source_document_id
                            if span.locator and "locator" not in mapping:
                                mapping["locator"] = span.locator
                        else:
                            stats.rejected_quotes += 1
                            mapping["verified"] = False
                            mapping["match_score"] = round(span.match_score, 3)
                            if len(stats.rejected_details) < 8:
                                stats.rejected_details.append({
                                    "quote_preview": cut_word_boundary(val, 100),
                                    "best_score": round(span.match_score, 3),
                                    "doc_hint": doc_hint,
                                    "pid_hint": pid_hint,
                                })
                    else:
                        self._verify_quotes_recursive(val, stats)
            case list() as seq:
                for item in seq:
                    self._verify_quotes_recursive(item, stats)
            case _:
                pass


class ContractAdapter:
    """Parses case.json output_contract across dict, JSON-schema properties, list[str] and list[dict] forms."""

    @classmethod
    def parse_contract(cls, case_data: dict[str, Any]) -> list[ContractFieldSpec]:
        raw_oc = case_data.get("output_contract")
        specs: list[ContractFieldSpec] = []
        seen: set[str] = set()

        def _push(key_name: str, spec_val: Any) -> None:
            k = str(key_name or "").strip()
            if not k or k in seen:
                return
            seen.add(k)
            is_path = (
                (isinstance(spec_val, dict) and str(spec_val.get("type") or "").lower() == "path")
                or (isinstance(spec_val, str) and spec_val.strip().lower() == "path")
            )
            specs.append(ContractFieldSpec(key=k, raw_spec=spec_val, is_path=is_path, semantic_role=cls._classify_role(k)))

        match raw_oc:
            case dict() as mapping:
                # Unwrap JSON-schema wrapper {"type": "object", "properties": {...}}
                props = mapping.get("properties")
                source_map = props if isinstance(props, dict) and props else mapping
                for key, spec in source_map.items():
                    _push(str(key), spec)
            case list() as seq:
                for item in seq:
                    if isinstance(item, str):
                        _push(item, "string")
                    elif isinstance(item, dict):
                        key_name = item.get("name") or item.get("key") or item.get("field") or item.get("id")
                        if key_name:
                            _push(str(key_name), item)
            case _:
                pass
        return specs

    @staticmethod
    def _classify_role(key: str) -> str:
        low = key.lower().replace("-", "_").strip()
        if low in ("case_id", "id"):
            return "case_id"
        if low in ("status", "state"):
            return "status"
        for needles, role in CONTRACT_ROLE_RULES:
            if any(tok in low for tok in needles):
                return role
        return "generic"


class DeliverableWriter:
    """Exports single canonical JSON/CSV/Markdown deliverables, review index, task sheet and <=19.5KB result.json."""

    def build_and_write(
        self,
        corpus: LoadedCorpus,
        bundle: SynthesisBundle,
        merge: AgentMergeSummary,
        out_dir: Path,
        result_path: Path,
        work_dir: Path | None = None,
    ) -> tuple[dict[str, Any], int, list[str]]:
        out_dir.mkdir(parents=True, exist_ok=True)
        result_path.parent.mkdir(parents=True, exist_ok=True)

        contract_specs = ContractAdapter.parse_contract(corpus.case_data)

        # Normalize status via single contract-safe gate
        norm_status, norm_note = normalize_run_status(bundle.status)
        bundle.status = norm_status
        if norm_note:
            bundle.uncertainties.append(
                UncertaintyNote(
                    kind="status_normalized",
                    item="status",
                    detail=norm_note,
                    resolution="Mapped status onto the 4-value contract vocabulary",
                )
            )

        matrix_payload = self._build_matrix_payload(bundle, merge, contract_specs)
        audit_payload = self._build_audit_payload(bundle, merge, contract_specs)
        cards_payload = self._build_cards_payload(bundle, merge, contract_specs)
        conflict_payload = self._build_conflict_payload(bundle, merge, contract_specs)
        report_md = self._resolve_report_markdown(bundle, merge, contract_specs, matrix_payload, audit_payload, conflict_payload)
        matrix_md = self._render_matrix_markdown(bundle, matrix_payload)
        matrix_csv = self._render_matrix_csv(matrix_payload)

        claims_list = self._build_claims_list(bundle, merge)
        evidence_list, anchor_stats = self._build_evidence_list(bundle, merge)
        uncertainty_list = self._build_uncertainty_list(bundle, merge)
        conflict_brief = self._build_top_level_conflict_attribution(bundle)
        noncomp_brief = self._build_top_level_noncomparable_conditions(bundle)
        change_log_entries = self._build_change_log(bundle, merge)

        written_files: list[str] = []
        self._write_json(out_dir / "comparison-matrix.json", matrix_payload)
        written_files.append("comparison-matrix.json")
        (out_dir / "comparison-matrix.md").write_text(matrix_md, encoding="utf-8")
        written_files.append("comparison-matrix.md")
        (out_dir / "comparison-matrix.csv").write_text(matrix_csv, encoding="utf-8")
        written_files.append("comparison-matrix.csv")
        self._write_json(out_dir / "comparability-audit.json", audit_payload)
        written_files.append("comparability-audit.json")
        self._write_json(out_dir / "evidence-cards.json", cards_payload)
        written_files.append("evidence-cards.json")
        self._write_json(out_dir / "conflict-analysis.json", conflict_payload)
        written_files.append("conflict-analysis.json")
        (out_dir / "synthesis-report.md").write_text(report_md, encoding="utf-8")
        written_files.append("synthesis-report.md")
        written_files.append("run-review.md")
        written_files.append("anomaly-report.json")

        # Emit case_id, status and ALL declared output_contract keys FIRST at Byte 0 of result.json!
        result_obj: dict[str, Any] = {
            "case_id": bundle.case_id,
            "status": bundle.status.value,
        }
        contract_key_names: set[str] = {"case_id", "status"}
        role_by_key: dict[str, str] = {}
        for spec in contract_specs:
            contract_key_names.add(spec.key)
            role_by_key[spec.key] = spec.semantic_role
            if spec.key in ("case_id", "status"):
                continue

            if spec.is_path:
                canonical_name = self._resolve_path_contract_file(
                    spec, out_dir, matrix_payload, audit_payload, report_md, merge, written_files
                )
                result_obj[spec.key] = {"type": "path", "value": canonical_name}
                continue

            baseline_val = self._value_for_role(
                spec,
                bundle,
                merge,
                matrix_payload,
                audit_payload,
                cards_payload,
                conflict_payload,
                claims_list,
                evidence_list,
                uncertainty_list,
                change_log_entries,
                written_files,
                anchor_stats,
                report_md,
            )
            agent_override = merge.adopted_contract_fields.get(spec.key)
            if agent_override is not None:
                result_obj[spec.key] = deep_merge_lossless(baseline_val, agent_override)
            else:
                result_obj[spec.key] = baseline_val

        # Append canonical envelope/audit metadata after declared contract keys (zero duplicate uncertainty/evidence!)
        result_obj.setdefault("status_reason", bundle.status_reason)
        result_obj.setdefault("executive_summary", merge.adopted_summary or bundle.executive_summary)
        result_obj.setdefault("pooling_decision", bundle.pooling_decision)
        result_obj.setdefault("comparable_subsets", bundle.comparable_subsets)
        result_obj.setdefault("conflict_attribution", conflict_brief)
        result_obj.setdefault("noncomparable_conditions", noncomp_brief)
        result_obj.setdefault("document_manifest", [m.to_dict() for m in bundle.manifest])
        if "evidence" not in result_obj:
            result_obj["evidence"] = evidence_list
        if "uncertainties" not in result_obj and "uncertainty" not in result_obj:
            result_obj["uncertainty"] = uncertainty_list
        result_obj["verification"] = {
            "agent_json_adopted": merge.adopted,
            "verified_quotes": anchor_stats["total_verified_anchors"] + merge.verified_quotes,
            "distinct_anchors": anchor_stats["distinct_anchors"],
            "distinct_documents": anchor_stats["distinct_documents"],
            "distinct_paragraphs": anchor_stats["distinct_paragraphs"],
            "snapped_quotes": merge.snapped_quotes,
            "rejected_quotes": merge.rejected_quotes,
            "illegal_pooling_blocked": len(merge.illegal_pooling_alerts),
            "match_threshold": 0.85,
        }
        result_obj["deliverables"] = sorted(set(written_files))
        result_obj.setdefault("change_log", change_log_entries)
        if merge.adopted_answers and "answers" not in result_obj:
            result_obj["answers"] = merge.adopted_answers

        # Independent post-assembly structural self-check before writing final files
        defects = ResultSelfChecker.check(result_obj, contract_specs, bundle)
        if defects:
            result_obj["status"] = RunStatus.PARTIAL.value
            bundle.status = RunStatus.PARTIAL
            result_obj["status_reason"] = (
                f"{result_obj.get('status_reason', '')}; self-check: {'; '.join(defects)}"
            ).strip("; ")
            unc_key = "uncertainties" if "uncertainties" in result_obj else "uncertainty"
            for defect in defects:
                entry = {
                    "kind": "self_check_defect",
                    "item": "result.json",
                    "detail": defect,
                    "resolution": "Downgraded status to partial pending resolution",
                }
                uncertainty_list.append(entry)
                if isinstance(result_obj.get(unc_key), list) and entry not in result_obj[unc_key]:
                    result_obj[unc_key].append(entry)

        # Write post-merge & post-selfcheck synced anomaly-report.json and human-readable run-review.md
        final_unc_list = (
            result_obj["uncertainties"]
            if isinstance(result_obj.get("uncertainties"), list)
            else (result_obj["uncertainty"] if isinstance(result_obj.get("uncertainty"), list) else uncertainty_list)
        )
        anomaly_payload = self._build_anomaly_payload(bundle, merge, final_unc_list)
        self._write_json(out_dir / "anomaly-report.json", anomaly_payload)
        review_md = self._render_run_review_markdown(result_obj, bundle, merge, evidence_list, final_unc_list)
        (out_dir / "run-review.md").write_text(review_md, encoding="utf-8")

        serialized_bytes = ResultBudgetCompactor.compact_and_serialize(
            result_obj,
            protected_keys=contract_key_names | {"case_id", "status", "status_reason", "pooling_decision"},
            role_by_key=role_by_key,
            bundle=bundle,
            byte_limit=RESULT_BYTE_LIMIT,
        )
        result_path.write_bytes(serialized_bytes)

        if work_dir is not None:
            work_dir.mkdir(parents=True, exist_ok=True)
            brief_md = self._render_stage_brief(corpus, bundle, contract_specs)
            (work_dir / "stage_brief.md").write_text(brief_md, encoding="utf-8")
            self._write_json(
                work_dir / "corpus_manifest.json",
                {
                    "case_id": bundle.case_id,
                    "contract_keys": [s.key for s in contract_specs],
                    "documents": [m.to_dict() for m in bundle.manifest],
                },
            )
            self._write_json(
                work_dir / "agent_tasks.json",
                self._build_agent_tasks_payload(corpus, bundle, contract_specs, claims_list),
            )

        return result_obj, len(serialized_bytes), result_obj["deliverables"]

    @staticmethod
    def _find_contract_override(
        role: str,
        merge: AgentMergeSummary,
        contract_specs: list[ContractFieldSpec],
    ) -> Any:
        for spec in contract_specs:
            if spec.semantic_role == role and spec.key in merge.adopted_contract_fields:
                return merge.adopted_contract_fields[spec.key]
        return None

    def _build_matrix_payload(
        self,
        bundle: SynthesisBundle,
        merge: AgentMergeSummary,
        contract_specs: list[ContractFieldSpec],
    ) -> dict[str, Any]:
        base: dict[str, Any] = {
            "case_id": bundle.case_id,
            "schema_version": "common_7field_matrix_v2",
            "field_dictionary": [
                {"field": f.key, "title": f.title, "scope": f.scope} for f in COMMON_FIELD_SPECS
            ],
            "three_state_policy": {
                "reported": "verified value with source_document_id, paragraph_id, locator and verbatim_quote",
                "not_reported": "value=null (never 0 or guessed default)",
                "not_applicable": "value=null when structurally inapplicable",
            },
            "rows": [p.to_matrix_row(quote_cap=220) for p in bundle.papers],
            "explicit_unreported_conditions": list(bundle.explicit_unreported_conditions),
            "missing_documents": [m.to_dict() for m in bundle.manifest if not m.readable],
        }
        if bundle.custom_target_fields:
            base["requested_target_fields"] = [cf.to_dict() for cf in bundle.custom_target_fields]
        if isinstance(merge.extra_sections.get("comparison_matrix"), dict):
            base = deep_merge_lossless(base, merge.extra_sections["comparison_matrix"])
        cf_override = self._find_contract_override("matrix", merge, contract_specs)
        if isinstance(cf_override, dict):
            base = deep_merge_lossless(base, cf_override)
        return base

    def _build_audit_payload(
        self,
        bundle: SynthesisBundle,
        merge: AgentMergeSummary,
        contract_specs: list[ContractFieldSpec],
    ) -> dict[str, Any]:
        base: dict[str, Any] = {
            "case_id": bundle.case_id,
            "axes_checked": list(bundle.requested_axes),
            "pooling_decision": bundle.pooling_decision,
            "comparable_subsets": bundle.comparable_subsets,
            "pooling_inclusion_exclusion": [entry.to_dict() for entry in bundle.pooling_registry],
            "pairwise_audits": [a.to_dict(quote_cap=200) for a in bundle.pair_audits],
            "noncomparable_pairs": [
                {"pair": [a.doc_a, a.doc_b], "blocking_axes": a.blocking_axes, "caution_axes": a.caution_axes, "summary": a.summary}
                for a in bundle.pair_audits
                if not a.allow_quantitative_pooling
            ],
        }
        if isinstance(merge.extra_sections.get("comparability_audit"), dict):
            base = deep_merge_lossless(base, merge.extra_sections["comparability_audit"])
        cf_override = self._find_contract_override("audit", merge, contract_specs)
        if isinstance(cf_override, dict):
            base = deep_merge_lossless(base, cf_override)
        return base

    def _build_cards_payload(
        self,
        bundle: SynthesisBundle,
        merge: AgentMergeSummary,
        contract_specs: list[ContractFieldSpec],
    ) -> dict[str, Any]:
        base = {
            "case_id": bundle.case_id,
            "cards": [c.to_dict(quote_cap=200) for c in bundle.evidence_cards],
        }
        if isinstance(merge.extra_sections.get("evidence_cards"), dict):
            base = deep_merge_lossless(base, merge.extra_sections["evidence_cards"])
        cf_override = self._find_contract_override("cards", merge, contract_specs)
        if isinstance(cf_override, dict):
            base = deep_merge_lossless(base, cf_override)
        return base

    def _build_conflict_payload(
        self,
        bundle: SynthesisBundle,
        merge: AgentMergeSummary,
        contract_specs: list[ContractFieldSpec],
    ) -> dict[str, Any]:
        base = {
            "case_id": bundle.case_id,
            "conflicts": [c.to_dict(quote_cap=200) for c in bundle.conflicts],
        }
        if isinstance(merge.extra_sections.get("conflict_analysis"), dict):
            base = deep_merge_lossless(base, merge.extra_sections["conflict_analysis"])
        cf_override = self._find_contract_override("conflicts", merge, contract_specs)
        if isinstance(cf_override, dict):
            base = deep_merge_lossless(base, cf_override)
        return base

    def _resolve_report_markdown(
        self,
        bundle: SynthesisBundle,
        merge: AgentMergeSummary,
        contract_specs: list[ContractFieldSpec],
        matrix_payload: dict[str, Any],
        audit_payload: dict[str, Any],
        conflict_payload: dict[str, Any],
    ) -> str:
        cf_override = self._find_contract_override("report", merge, contract_specs)
        if isinstance(cf_override, str) and cf_override.strip():
            return cf_override.strip() + "\n"
        return self._render_synthesis_markdown(bundle, merge, matrix_payload, audit_payload, conflict_payload)

    @staticmethod
    def _build_change_log(bundle: SynthesisBundle, merge: AgentMergeSummary) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = [
            {
                "change_id": "C001",
                "stage": "deterministic_extraction_and_6axis_audit",
                "files": [m.filename for m in bundle.manifest if m.readable],
                "documents": len(bundle.papers),
                "pairs": len(bundle.pair_audits),
                "tables_parsed": len(bundle.extracted_tables),
            }
        ]
        if merge.adopted:
            entries.append({
                "change_id": "C002",
                "stage": "agent_synthesis_adopted",
                "source": merge.source_path,
                "verified_quotes": merge.verified_quotes,
                "snapped_quotes": merge.snapped_quotes,
                "rejected_quotes": merge.rejected_quotes,
            })
        if merge.rejected_quotes > 0 or merge.illegal_pooling_alerts:
            entries.append({
                "change_id": "C003",
                "stage": "verification_gate_rejections",
                "rejected_quotes": merge.rejected_quotes,
                "illegal_pooling_blocked": len(merge.illegal_pooling_alerts),
            })
        return entries

    @staticmethod
    def _build_anomaly_payload(
        bundle: SynthesisBundle,
        merge: AgentMergeSummary,
        uncertainty_list: list[dict[str, Any]],
    ) -> dict[str, Any]:
        not_reported_cells: list[dict[str, Any]] = []
        missing_locations: list[dict[str, Any]] = []
        status_counts: dict[str, int] = {
            "reported": 0,
            "not_reported": 0,
            "source_conflict": 0,
            "extraction_failed": 0,
        }
        for paper in bundle.papers:
            for fname, cell in paper.fields.items():
                if cell.reporting_state is ReportingState.REPORTED:
                    status_counts["reported"] += 1
                    if cell.anchor is None or not cell.anchor.verbatim_quote or not cell.anchor.paragraph_id:
                        missing_locations.append({
                            "source_document_id": paper.source_document_id,
                            "field": fname,
                            "detail": "Reported field lacks verbatim quote or paragraph_id locator",
                        })
                elif cell.reporting_state is ReportingState.NOT_REPORTED:
                    status_counts["not_reported"] += 1
                    not_reported_cells.append({
                        "source_document_id": paper.source_document_id,
                        "field": fname,
                        "reporting_state": "not_reported",
                        "value": None,
                        "note": cell.note,
                        "paragraph_id": cell.anchor.paragraph_id if cell.anchor else "",
                        "verbatim_quote": cell.anchor.verbatim_quote if cell.anchor else "",
                    })
            for stmt in paper.unreported_statements:
                not_reported_cells.append({
                    "source_document_id": paper.source_document_id,
                    "field": f"subcondition:{stmt.get('topic', 'omitted')}",
                    "reporting_state": "not_reported",
                    "value": None,
                    "note": "explicitly omitted/not reported in source prose",
                    "paragraph_id": str(stmt.get("paragraph_id") or ""),
                    "verbatim_quote": str(stmt.get("verbatim_quote") or ""),
                })

        for cf in bundle.custom_target_fields:
            if cf.field_status in status_counts:
                status_counts[cf.field_status] += 1

        merged_explicit = list(bundle.explicit_unreported_conditions)
        seen_topics = {
            (str(x.get("source_document_id") or "").lower(), str(x.get("topic") or "").lower())
            for x in merged_explicit
        }
        for u in merge.adopted_uncertainties:
            kind_low = str(u.get("kind") or "").lower()
            if any(tok in kind_low for tok in ("not_reported", "unreported", "omitted", "missing")):
                item_str = str(u.get("item") or "").strip()
                docs = u.get("documents") if isinstance(u.get("documents"), list) else []
                doc_id = str(docs[0]) if docs else (bundle.papers[0].source_document_id if len(bundle.papers) == 1 else "")
                key = (doc_id.lower(), item_str.lower())
                if item_str and key not in seen_topics:
                    seen_topics.add(key)
                    merged_explicit.append({
                        "source_document_id": doc_id,
                        "topic": item_str,
                        "paragraph_id": "",
                        "detail": str(u.get("detail") or ""),
                        "from_agent_synthesis": True,
                    })

        return {
            "self_reported": True,
            "note": "Anomalies, unreported conditions, comparability blocks and table/text conflicts detected deterministically and reported transparently.",
            "case_id": bundle.case_id,
            "status": bundle.status.value,
            "status_counts": status_counts,
            "counts": {
                "manifest_documents": len(bundle.manifest),
                "readable_documents": len(bundle.papers),
                "pairwise_audits": len(bundle.pair_audits),
                "comparable_pairs": sum(1 for a in bundle.pair_audits if a.allow_quantitative_pooling),
                "noncomparable_pairs": sum(1 for a in bundle.pair_audits if not a.allow_quantitative_pooling),
                "not_reported_cells": len(not_reported_cells),
                "explicit_unreported_conditions": len(merged_explicit),
                "tables_extracted": len(bundle.extracted_tables),
                "table_conflicts": len(bundle.table_conflicts),
                "value_conflicts": len(bundle.value_conflicts),
                "missing_locations": len(missing_locations),
                "conflicts_logged": len(bundle.conflicts),
                "uncertainties_logged": len(uncertainty_list),
                "agent_rejected_quotes": merge.rejected_quotes,
                "illegal_pooling_blocked": len(merge.illegal_pooling_alerts),
            },
            "not_reported_cells": not_reported_cells,
            "explicit_unreported_conditions": merged_explicit,
            "tables": [t.to_summary_dict() for t in bundle.extracted_tables],
            "table_conflicts": list(bundle.table_conflicts),
            "value_conflicts": list(bundle.value_conflicts),
            "missing_locations": missing_locations,
            "uncertainties_summary": [
                {"kind": u.get("kind"), "item": u.get("item")} for u in uncertainty_list
            ],
            "blocked_pairs": [
                {"pair": [a.doc_a, a.doc_b], "blocking_axes": a.blocking_axes, "caution_axes": a.caution_axes}
                for a in bundle.pair_audits
                if not a.allow_quantitative_pooling
            ],
            "illegal_pooling_alerts": list(merge.illegal_pooling_alerts),
            "rejected_agent_quotes": merge.rejected_details,
        }

    @staticmethod
    def _build_top_level_conflict_attribution(bundle: SynthesisBundle) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for conf in bundle.conflicts:
            out.append({
                "conflict_id": conf.conflict_id,
                "documents": list(conf.documents),
                "category": conf.category.value,
                "severity": conf.severity,
                "divergent_axes": list(conf.divergent_axes),
                "explanation": conf.explanation,
                "anchors": [a.to_dict(quote_cap=160) for a in conf.anchors[:2]],
            })
        return out

    @staticmethod
    def _build_top_level_noncomparable_conditions(bundle: SynthesisBundle) -> dict[str, Any]:
        return {
            "pooling_decision": bundle.pooling_decision,
            "blocked_pairs": [
                {
                    "pair": [a.doc_a, a.doc_b],
                    "verdict": a.overall_verdict.value,
                    "blocking_axes": list(a.blocking_axes),
                    "caution_axes": list(a.caution_axes),
                    "summary": a.summary,
                }
                for a in bundle.pair_audits
                if not a.allow_quantitative_pooling
            ],
            "explicit_unreported_conditions": [
                {
                    "source_document_id": item.get("source_document_id"),
                    "topic": item.get("topic"),
                    "paragraph_id": item.get("paragraph_id"),
                    "verbatim_quote": cut_raw_prefix_word_boundary(str(item.get("verbatim_quote") or ""), 160),
                }
                for item in bundle.explicit_unreported_conditions
            ],
        }

    @staticmethod
    def _build_claims_list(bundle: SynthesisBundle, merge: AgentMergeSummary) -> list[dict[str, Any]]:
        if merge.adopted_claims:
            default_doc_id = bundle.papers[0].source_document_id if bundle.papers else ""
            enriched: list[dict[str, Any]] = []
            for raw_claim in merge.adopted_claims:
                claim = copy.deepcopy(raw_claim)
                ev_list = claim.get("evidence") if isinstance(claim.get("evidence"), list) else []
                first_ev = next((e for e in ev_list if isinstance(e, dict)), {})
                if not claim.get("kind"):
                    claim["kind"] = "reported"
                src_doc = str(
                    claim.get("source_document_id")
                    or claim.get("source_id")
                    or first_ev.get("source_document_id")
                    or first_ev.get("source_id")
                    or default_doc_id
                ).strip()
                if src_doc:
                    claim.setdefault("source_document_id", src_doc)
                    claim.setdefault("source_id", src_doc)
                loc = str(
                    claim.get("location")
                    or first_ev.get("locator")
                    or first_ev.get("paragraph_id")
                    or "source_text"
                ).strip()
                if loc:
                    claim["location"] = loc
                enriched.append(claim)
            return enriched
        claims: list[dict[str, Any]] = []
        for paper in bundle.papers:
            m_cell = paper.fields["evaluation_metric"]
            c_cell = paper.fields["main_conclusion"]
            anchor = m_cell.anchor or c_cell.anchor
            if anchor is None:
                continue
            claims.append({
                "kind": "reported",
                "text": str(c_cell.value or m_cell.value or paper.title),
                "source_id": anchor.source_document_id,
                "source_document_id": anchor.source_document_id,
                "location": anchor.locator,
                "evidence": [anchor.to_dict(quote_cap=200)],
            })
        for audit in bundle.pair_audits:
            anchors: list[dict[str, Any]] = []
            for ax in audit.axes.values():
                for sp in ax.anchors:
                    if len(anchors) < 2:
                        anchors.append(sp.to_dict(quote_cap=180))
            claims.append({
                "kind": "comparability_verdict",
                "text": audit.summary,
                "source_id": f"{audit.doc_a}+{audit.doc_b}",
                "source_document_id": f"{audit.doc_a}+{audit.doc_b}",
                "location": "pairwise_6axis_audit",
                "evidence": anchors,
            })
        return claims

    @staticmethod
    def _build_evidence_list(
        bundle: SynthesisBundle,
        merge: AgentMergeSummary,
    ) -> tuple[list[dict[str, Any]], dict[str, int]]:
        """Collect and verify ALL distinct cell, omission, card and conflict anchors across papers."""
        by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
        total_verified = 0
        docs_seen: set[str] = set()
        pids_seen: set[str] = set()

        def _register(doc_id: str, pid: str, locator: str, quote: str, role_tag: str, score: float = 1.0) -> None:
            nonlocal total_verified
            q_clean = cut_raw_prefix_word_boundary(quote, 200)
            if not q_clean:
                return
            total_verified += 1
            if doc_id:
                docs_seen.add(doc_id)
            if pid:
                pids_seen.add(pid)
            dedup_key = (doc_id, pid, " ".join(q_clean.lower().split()))
            existing = by_key.get(dedup_key)
            if existing is not None:
                if role_tag not in existing["supported_fields"]:
                    existing["supported_fields"].append(role_tag)
                return
            by_key[dedup_key] = {
                "source_document_id": doc_id,
                "source_id": doc_id,
                "paragraph_id": pid,
                "locator": locator,
                "verbatim_quote": q_clean,
                "quote": q_clean,
                "match_score": round(score, 3),
                "verified": True,
                "supported_fields": [role_tag],
            }

        for paper in bundle.papers:
            for fname, cell in paper.fields.items():
                if cell.anchor is not None and cell.anchor.verified:
                    _register(
                        cell.anchor.source_document_id,
                        cell.anchor.paragraph_id,
                        cell.anchor.locator,
                        cell.anchor.verbatim_quote,
                        fname,
                        cell.anchor.match_score,
                    )
            for stmt in paper.unreported_statements:
                _register(
                    str(stmt.get("source_document_id") or paper.source_document_id),
                    str(stmt.get("paragraph_id") or ""),
                    str(stmt.get("locator") or ""),
                    str(stmt.get("verbatim_quote") or ""),
                    f"omitted:{stmt.get('topic', 'condition')}",
                    1.0,
                )

        for conf in bundle.conflicts:
            for sp in conf.anchors:
                if sp.verified:
                    _register(sp.source_document_id, sp.paragraph_id, sp.locator, sp.verbatim_quote, f"conflict:{conf.conflict_id}", sp.match_score)

        anchors_out = list(by_key.values())
        stats = {
            "total_verified_anchors": total_verified,
            "distinct_anchors": len(anchors_out),
            "distinct_documents": len(docs_seen),
            "distinct_paragraphs": len(pids_seen),
        }
        return anchors_out, stats

    @staticmethod
    def _build_uncertainty_list(bundle: SynthesisBundle, merge: AgentMergeSummary) -> list[dict[str, Any]]:
        items = [u.to_dict() for u in bundle.uncertainties]
        for extra in merge.adopted_uncertainties:
            if extra not in items:
                items.append(extra)
        return items

    def _resolve_path_contract_file(
        self,
        spec: ContractFieldSpec,
        out_dir: Path,
        matrix_payload: dict[str, Any],
        audit_payload: dict[str, Any],
        report_md: str,
        merge: AgentMergeSummary,
        written_files: list[str],
    ) -> str:
        """Map path-type contract key to the SINGLE canonical deliverable filename (zero duplicates!)."""
        canonical = CANONICAL_ROLE_FILENAMES.get(spec.semantic_role)
        if canonical is not None:
            return canonical

        safe_stem = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "-" for ch in spec.key).strip("-") or "artifact"
        fname = f"{safe_stem}.json"
        agent_override = merge.adopted_contract_fields.get(spec.key)
        payload = agent_override if agent_override is not None else {
            "case_id": matrix_payload.get("case_id"),
            "summary": cut_word_boundary(report_md, 1500),
            "pooling_decision": audit_payload.get("pooling_decision"),
        }
        self._write_json(out_dir / fname, payload)
        if fname not in written_files:
            written_files.append(fname)
        return fname

    @staticmethod
    def _value_for_role(
        spec: ContractFieldSpec,
        bundle: SynthesisBundle,
        merge: AgentMergeSummary,
        matrix_payload: dict[str, Any],
        audit_payload: dict[str, Any],
        cards_payload: dict[str, Any],
        conflict_payload: dict[str, Any],
        claims_list: list[dict[str, Any]],
        evidence_list: list[dict[str, Any]],
        uncertainty_list: list[dict[str, Any]],
        change_log_entries: list[dict[str, Any]],
        written_files: list[str],
        anchor_stats: dict[str, int],
        report_md: str,
    ) -> Any:
        role = spec.semantic_role
        match role:
            case "status_reason":
                return bundle.status_reason
            case "matrix":
                return matrix_payload
            case "target_fields":
                return [cf.to_dict() for cf in bundle.custom_target_fields] if bundle.custom_target_fields else matrix_payload
            case "audit":
                return audit_payload
            case "cards":
                return cards_payload
            case "conflicts":
                return conflict_payload
            case "claims":
                return claims_list
            case "answers":
                if merge.adopted_answers:
                    return merge.adopted_answers
                if bundle.custom_target_fields:
                    return [cf.to_dict() for cf in bundle.custom_target_fields]
                return [
                    {
                        "question": bundle.question,
                        "answer": merge.adopted_summary or bundle.executive_summary,
                        "status": bundle.status.value,
                        "evidence": evidence_list[:4],
                    }
                ]
            case "questions":
                return list(bundle.open_questions) or [bundle.question]
            case "unanswered":
                unans = [
                    {
                        "item": u.get("item", ""),
                        "reason": u.get("detail", ""),
                        "resolution": u.get("resolution", ""),
                    }
                    for u in uncertainty_list
                    if any(tok in str(u.get("kind") or "") for tok in ("missing", "not_reported", "unattached", "block"))
                ]
                return unans
            case "evidence":
                return evidence_list
            case "evidence_map":
                return [
                    {
                        "card_id": c.card_id,
                        "source_document_id": c.source_document_id,
                        "claim": cut_word_boundary(c.claim, 160),
                        "anchors": [a.to_dict(quote_cap=160) for a in c.anchors[:2]],
                    }
                    for c in bundle.evidence_cards
                ]
            case "uncertainties":
                return uncertainty_list
            case "report":
                return merge.adopted_deliverable or cut_word_boundary(report_md, 2400)
            case "coverage":
                return bundle.coverage_info
            case "preserved":
                return bundle.preserved_anchors
            case "change_log":
                return change_log_entries
            case "source":
                return {
                    "files": [m.filename for m in bundle.manifest if m.readable],
                    "documents": [m.source_document_id for m in bundle.manifest],
                    "characters": sum(m.char_count for m in bundle.manifest),
                }
            case "editable_sources":
                return [
                    {
                        "path": m.filename,
                        "source_document_id": m.source_document_id,
                        "readable": m.readable,
                        "backend": m.extraction_backend,
                    }
                    for m in bundle.manifest
                ]
            case "exports":
                return [{"filename": fn, "status": "produced"} for fn in sorted(set(written_files))]
            case "compliance_checks":
                return {
                    "status": "not_applicable",
                    "checks": [],
                    "note": "Reading comparison track produces structured JSON/CSV/Markdown tables rather than visual print exports.",
                }
            case "quality":
                return {
                    "documents_read": len(bundle.papers),
                    "paragraphs_read": bundle.coverage_info.get("paragraphs_read", 0),
                    "claims_extracted": len(claims_list),
                    "evidence_items": len(evidence_list),
                    "verified_quotes": anchor_stats["total_verified_anchors"] + merge.verified_quotes,
                    "rejected_quotes": merge.rejected_quotes,
                }
            case "tables":
                return [t.to_summary_dict() for t in bundle.extracted_tables]
            case "figures":
                return [a for a in bundle.preserved_anchors if a.get("kind") == "figures"]
            case "references":
                return [a for a in bundle.preserved_anchors if a.get("kind") == "citations"]
            case "glossary":
                return [{"field": f.key, "title": f.title, "scope": f.scope} for f in COMMON_FIELD_SPECS]
            case "metadata":
                return {
                    "skill": "multidoc-synthesis-matrix",
                    "version": "2.2.0",
                    "deterministic": True,
                    "documents_indexed": len(bundle.papers),
                }
            case "result_overview":
                compact_rows = [
                    {
                        "source_document_id": r["source_document_id"],
                        "title": r.get("title", ""),
                        "fields": {
                            fk: {
                                "reporting_state": fv.get("reporting_state"),
                                "value": fv.get("value"),
                                "unit": fv.get("unit"),
                                "paragraph_id": fv.get("paragraph_id"),
                            }
                            for fk, fv in r.get("fields", {}).items()
                        },
                    }
                    for r in matrix_payload.get("rows", [])
                ]
                return {
                    "summary": merge.adopted_summary or bundle.executive_summary,
                    "pooling_decision": bundle.pooling_decision,
                    "comparable_subsets": bundle.comparable_subsets,
                    "pooling_inclusion_exclusion": [e.to_dict() for e in bundle.pooling_registry],
                    "full_matrix_artifact": "comparison-matrix.json",
                    "comparison_matrix_rows": compact_rows,
                    "pairwise_verdicts": [
                        {
                            "pair": [a.doc_a, a.doc_b],
                            "verdict": a.overall_verdict.value,
                            "allow_quantitative_pooling": a.allow_quantitative_pooling,
                            "blocking_axes": a.blocking_axes,
                        }
                        for a in bundle.pair_audits
                    ],
                    "conflicts": conflict_payload["conflicts"],
                }
            case _:
                k_low = spec.key.lower()
                if k_low.endswith(("s", "_list", "_records", "_items")):
                    return [
                        {
                            "source_document_id": p.source_document_id,
                            "summary": str(p.fields["main_conclusion"].value or p.title),
                            "metric": p.fields["evaluation_metric"].value,
                        }
                        for p in bundle.papers
                    ]
                if any(tok in k_low for tok in ("map", "dict", "index")):
                    return {p.source_document_id: str(p.fields["evaluation_metric"].value or "not_reported") for p in bundle.papers}
                return {
                    "summary": merge.adopted_summary or bundle.executive_summary,
                    "pooling_decision": bundle.pooling_decision,
                    "documents": [p.source_document_id for p in bundle.papers],
                    "coverage": bundle.coverage_info,
                }

    @staticmethod
    def _render_matrix_markdown(bundle: SynthesisBundle, matrix_payload: dict[str, Any]) -> str:
        lines = [
            f"# Common-Field Comparison Matrix ({bundle.case_id})",
            "",
            f"- Question: {bundle.question}",
            f"- Readable documents: {len(bundle.papers)} / {len(bundle.manifest)}",
            f"- Pooling decision: `{bundle.pooling_decision}`",
            "",
            "| Document ID | Field | State | Value | Unit | Locator | Verbatim Quote |",
            "|---|---|---|---|---|---|---|",
        ]
        for row in matrix_payload.get("rows", []):
            did = row["source_document_id"]
            for fname, cell in row.get("fields", {}).items():
                val = "null (not_reported)" if cell.get("value") is None else str(cell.get("value")).replace("|", "/")
                unit = str(cell.get("unit") or "-")
                loc = str(cell.get("locator") or cell.get("paragraph_id") or "-")
                quote_raw = str(cell.get("verbatim_quote") or "").replace("|", "/").replace("\n", " ")
                quote = cut_raw_prefix_word_boundary(quote_raw, 140)
                lines.append(f"| {did} | {fname} | {cell.get('reporting_state')} | {val} | {unit} | {loc} | {quote} |")
        return "\n".join(lines) + "\n"

    @staticmethod
    def _render_matrix_csv(matrix_payload: dict[str, Any]) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow([
            "source_document_id", "filename", "field", "reporting_state",
            "value", "unit", "paragraph_id", "locator", "verbatim_quote", "note",
        ])
        for row in matrix_payload.get("rows", []):
            did = row.get("source_document_id", "")
            fname_doc = row.get("filename", "")
            for field_name, cell in (row.get("fields") or {}).items():
                val_str = "" if cell.get("value") is None else str(cell.get("value"))
                writer.writerow([
                    did,
                    fname_doc,
                    field_name,
                    cell.get("reporting_state", ""),
                    val_str,
                    cell.get("unit") or "",
                    cell.get("paragraph_id") or "",
                    cell.get("locator") or "",
                    cell.get("verbatim_quote") or "",
                    cell.get("note") or "",
                ])
        return buf.getvalue()

    @staticmethod
    def _render_synthesis_markdown(
        bundle: SynthesisBundle,
        merge: AgentMergeSummary,
        matrix_payload: dict[str, Any],
        audit_payload: dict[str, Any],
        conflict_payload: dict[str, Any],
    ) -> str:
        lines = [
            f"# Multi-Document Comparison & Synthesis Report ({bundle.case_id})",
            "",
            "## Executive Summary",
            merge.adopted_summary or bundle.executive_summary,
            "",
            f"- **Status**: `{bundle.status.value}` — {bundle.status_reason}",
            f"- **Pooling Policy**: `{bundle.pooling_decision}`",
            f"- **Comparable Subsets**: `{bundle.comparable_subsets}`",
            "",
            "## Pooling Inclusion & Exclusion Registry",
            "| Document ID | Disposition | Subset | Blocking Axes | Rationale |",
            "|---|---|---|---|---|",
        ]
        for entry in bundle.pooling_registry:
            lines.append(
                f"| {entry.source_document_id} | {entry.disposition} | {entry.subset_id or '-'} | "
                f"{', '.join(entry.blocking_axes) or '-'} | {entry.rationale} |"
            )
        lines.extend(["", "## 6-Axis Comparability Precheck"])
        if not bundle.pair_audits:
            lines.append("- Pairwise comparability not applicable (< 2 readable documents).")
        for audit in bundle.pair_audits:
            lines.append(f"### {audit.doc_a} vs {audit.doc_b} — `{audit.overall_verdict.value}`")
            lines.append(f"- Allow quantitative pooling: `{audit.allow_quantitative_pooling}`")
            lines.append(f"- Blocking axes: `{audit.blocking_axes}` | Caution axes: `{audit.caution_axes}`")
            for ax_id, judge in audit.axes.items():
                lines.append(
                    f"- **{ax_id}** ({judge.universal_dimension}): `{judge.verdict.value}` — {judge.rationale} "
                    f"[{audit.doc_a}={judge.doc_a_summary}; {audit.doc_b}={judge.doc_b_summary}]"
                )
            lines.append("")

        lines.append("## Conflict & Contradiction Reconciliation")
        if not conflict_payload.get("conflicts"):
            lines.append("- No cross-document conflicts evaluated.")
        for conf in conflict_payload.get("conflicts", []):
            lines.append(
                f"- **{conf['conflict_id']}** ({' vs '.join(conf['documents'])}) "
                f"`{conf['category']}` [{conf['severity']}]: {conf['explanation']}"
            )
        lines.append("")

        if bundle.extracted_tables or bundle.table_conflicts or bundle.value_conflicts:
            lines.append("## Tabular Audit & Cross-Check")
            lines.append(f"- Tables parsed: {len(bundle.extracted_tables)} | Intra-table conflicts: {len(bundle.table_conflicts)} | Prose-vs-table conflicts: {len(bundle.value_conflicts)}")
            for vc in bundle.value_conflicts[:6]:
                lines.append(f"- Value conflict ({vc.get('source_document_id')} / {vc.get('table_id')}): prose={vc.get('text_value')} vs table={vc.get('table_value')}")
            lines.append("")

        if merge.adopted_deliverable:
            lines.append("## Agent Synthesis Notes")
            lines.append(merge.adopted_deliverable)
            lines.append("")

        lines.append("## Unreported Conditions & Uncertainties Retained")
        for note in bundle.uncertainties:
            lines.append(f"- `{note.kind}` ({note.item}): {note.detail} -> {note.resolution}")
        return "\n".join(lines) + "\n"

    @staticmethod
    def _render_run_review_markdown(
        result_obj: dict[str, Any],
        bundle: SynthesisBundle,
        merge: AgentMergeSummary,
        evidence_list: list[dict[str, Any]],
        uncertainty_list: list[dict[str, Any]],
    ) -> str:
        lines = [
            f"# Run Review & Evidence Index — {bundle.case_id}",
            "",
            f"- Status: `{result_obj.get('status')}`",
            f"- Reason: {result_obj.get('status_reason', '')}",
            f"- Readable documents: {len(bundle.papers)} / {len(bundle.manifest)}",
            f"- Pooling decision: `{bundle.pooling_decision}`",
            f"- Distinct verified anchors: {len(evidence_list)}",
            f"- Uncertainties logged: {len(uncertainty_list)}",
            f"- Agent synthesis adopted: `{merge.adopted}` (verified_quotes={merge.verified_quotes}, rejected_quotes={merge.rejected_quotes})",
            "",
            "## Document Coverage",
        ]
        for m in bundle.manifest:
            lines.append(
                f"- `{m.source_document_id}` ({m.filename}): readable={m.readable}, paras={m.paragraph_count}, "
                f"sha12={m.content_sha12 or '-'}, backend={m.extraction_backend}" + (f", issue={m.issue}" if m.issue else "")
            )
        lines.extend(["", "## Verbatim Evidence Index"])
        for ev in evidence_list[:80]:
            lines.append(
                f"- **{ev.get('paragraph_id', '')}** (`{ev.get('source_document_id', '')}` | {ev.get('locator', '')}): "
                f"\"{ev.get('verbatim_quote', '')}\""
            )
        lines.extend(["", "## Uncertainty & Boundary Register"])
        for u in uncertainty_list[:60]:
            lines.append(f"- `[{u.get('kind')}]` **{u.get('item')}**: {u.get('detail')} -> {u.get('resolution')}")
        return "\n".join(lines) + "\n"

    @staticmethod
    def _build_agent_tasks_payload(
        corpus: LoadedCorpus,
        bundle: SynthesisBundle,
        contract_specs: list[ContractFieldSpec],
        claims_list: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return {
            "case_id": bundle.case_id,
            "question": bundle.question,
            "contract_keys": [s.key for s in contract_specs],
            "contract_semantics": {s.key: s.semantic_role for s in contract_specs},
            "documents": [m.to_dict() for m in bundle.manifest],
            "open_questions": list(bundle.open_questions),
            "evidence_anchors": [p.to_brief_dict(quote_limit=220) for p in corpus.paragraphs[:120]],
            "draft_claims": claims_list[:15],
            "write_target": "/app/work/agent_synthesis.json",
            "verification_rule": "Every quote must match raw source text at >= 0.85 similarity (prefer exact copy from stage_brief.md without ellipsis).",
        }

    @staticmethod
    def _render_stage_brief(
        corpus: LoadedCorpus,
        bundle: SynthesisBundle,
        contract_specs: list[ContractFieldSpec],
    ) -> str:
        """Emit compact <= 6 KB briefing so Harbor agent finishes cleanly within 4 turns."""
        lines = [
            f"# Stage-A Corpus & 6-Axis Precheck Brief ({bundle.case_id})",
            f"- Status (deterministic): `{bundle.status.value}` | Pooling: `{bundle.pooling_decision}`",
            f"- Contract keys: `{[s.key for s in contract_specs]}`",
            f"- Path-type keys: `{[s.key for s in contract_specs if s.is_path]}`",
            f"- Tables extracted: `{len(bundle.extracted_tables)}` | Target fields: `{len(bundle.custom_target_fields)}`",
            "",
            "## Official Document Manifest & Exact Verbatim Anchors",
        ]
        for mdoc in bundle.manifest:
            lines.append(
                f"- `{mdoc.source_document_id}` ({mdoc.filename}): readable={mdoc.readable}, "
                f"paras={mdoc.paragraph_count}, sha12={mdoc.content_sha12 or '-'}, backend={mdoc.extraction_backend}"
                + (f", issue={mdoc.issue}" if mdoc.issue else "")
            )
            for para in corpus.paragraphs_by_doc.get(mdoc.source_document_id, [])[:5]:
                snippet = cut_raw_prefix_word_boundary(" ".join(para.raw_text.split()), 190)
                lines.append(f"  - `{para.paragraph_id}` [{para.locator}]: \"{snippet}\"")
        lines.append("")
        lines.append("## 6-Axis Pairwise Precheck")
        for audit in bundle.pair_audits[:12]:
            lines.append(
                f"- `{audit.doc_a}` vs `{audit.doc_b}` -> `{audit.overall_verdict.value}` "
                f"(pool={audit.allow_quantitative_pooling}, block={audit.blocking_axes}, caution={audit.caution_axes})"
            )
        if bundle.explicit_unreported_conditions:
            lines.append("")
            lines.append("## Explicit Unreported Conditions")
            for item in bundle.explicit_unreported_conditions[:10]:
                lines.append(f"- `{item.get('source_document_id')}` ({item.get('paragraph_id')}): {item.get('topic')}")
        text = "\n".join(lines) + "\n"
        return cut_word_boundary(text, 5900) + "\n"

    @staticmethod
    def _write_json(path: Path, payload: Any) -> None:
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


class ResultBudgetCompactor:
    """Guarantees final result.json stays strictly <= 19,500 UTF-8 bytes even on 5-20 doc inline contracts."""

    @classmethod
    def compact_and_serialize(
        cls,
        payload: dict[str, Any],
        protected_keys: set[str],
        role_by_key: dict[str, str],
        bundle: SynthesisBundle,
        byte_limit: int = RESULT_BYTE_LIMIT,
    ) -> bytes:
        pretty = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        if len(pretty) <= byte_limit - 1000:
            return pretty

        work = copy.deepcopy(payload)
        raw = cls._dump_compact(work)
        if len(raw) <= byte_limit:
            return raw

        cls._trim_strings_word_safe(work, quote_cap=140, text_cap=300)
        raw = cls._dump_compact(work)
        if len(raw) <= byte_limit:
            return raw

        for aux_key, cap in (("conflict_attribution", 8), ("change_log", 4), ("evidence", 16), ("uncertainty", 12)):
            if len(raw) <= byte_limit:
                break
            if aux_key not in protected_keys and isinstance(work.get(aux_key), list) and len(work[aux_key]) > cap:
                work[aux_key] = work[aux_key][:cap]
                raw = cls._dump_compact(work)

        for list_cap, str_cap in ((10, 220), (6, 160)):
            if len(raw) <= byte_limit:
                break
            cls._trim_collections_word_safe(work, list_cap=list_cap, str_cap=str_cap)
            raw = cls._dump_compact(work)

        if len(raw) > byte_limit:
            for key in list(work.keys()):
                if len(raw) <= byte_limit:
                    break
                if key in ("case_id", "status", "status_reason", "deliverables", "verification", "pooling_decision"):
                    continue
                val = work[key]
                val_bytes = len(json.dumps(val, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
                if val_bytes <= 1600:
                    continue
                if key in ("evidence", "uncertainty", "uncertainties", "claims", "answers") and isinstance(val, list):
                    work[key] = val[:4]
                    raw = cls._dump_compact(work)
                elif isinstance(val, (dict, list)):
                    role = role_by_key.get(key) or ContractAdapter._classify_role(key)
                    work[key] = cls._make_compact_digest(role, key, val, bundle)
                    raw = cls._dump_compact(work)

        if len(raw) > byte_limit:
            cls._tighten_extreme_payload(work, protected_keys, bundle, byte_limit)
            raw = cls._dump_compact(work)

        return raw

    @staticmethod
    def _dump_compact(obj: Any) -> bytes:
        return (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")

    @staticmethod
    def _make_compact_digest(role: str, key: str, val: Any, bundle: SynthesisBundle) -> dict[str, Any]:
        all_doc_ids = [m.source_document_id for m in bundle.manifest]
        blocking_counts = Counter(ax for a in bundle.pair_audits for ax in a.blocking_axes)
        comparable_pairs = sum(1 for a in bundle.pair_audits if a.allow_quantitative_pooling)
        noncomp_pairs = len(bundle.pair_audits) - comparable_pairs
        artifact_file = CANONICAL_ROLE_FILENAMES.get(role, "comparison-matrix.json")

        base_digest: dict[str, Any] = {
            "compact_inline_summary": True,
            "full_artifact": artifact_file,
            "document_ids": all_doc_ids,
            "documents_count": len(bundle.papers),
            "pooling_decision": bundle.pooling_decision,
            "comparable_subsets": bundle.comparable_subsets,
        }

        match role:
            case "matrix":
                base_digest["unreported_cells_count"] = sum(
                    1
                    for p in bundle.papers
                    for c in p.fields.values()
                    if c.reporting_state is ReportingState.NOT_REPORTED
                )
                base_digest["explicit_unreported_count"] = len(bundle.explicit_unreported_conditions)
                base_digest["sample_metrics"] = [
                    {
                        "source_document_id": p.source_document_id,
                        "metric": p.fields["evaluation_metric"].value,
                        "unit": p.fields["evaluation_metric"].unit,
                        "data_source_state": p.fields["data_source"].reporting_state.value,
                    }
                    for p in bundle.papers[:8]
                ]
            case "audit":
                base_digest["pairs_audited"] = len(bundle.pair_audits)
                base_digest["comparable_pairs"] = comparable_pairs
                base_digest["noncomparable_pairs"] = noncomp_pairs
                base_digest["blocking_axes_counts"] = dict(blocking_counts)
            case "conflicts":
                cat_counts = Counter(c.category.value for c in bundle.conflicts)
                base_digest["conflicts_count"] = len(bundle.conflicts)
                base_digest["category_counts"] = dict(cat_counts)
                base_digest["sample_conflicts"] = [
                    {"pair": list(c.documents), "category": c.category.value, "divergent_axes": list(c.divergent_axes)}
                    for c in bundle.conflicts[:4]
                ]
            case "cards":
                base_digest["cards_count"] = len(bundle.evidence_cards)
                base_digest["card_ids"] = [c.card_id for c in bundle.evidence_cards]
            case "evidence":
                base_digest["full_artifact"] = "evidence-cards.json"
                base_digest["total_items"] = len(val) if isinstance(val, list) else 1
                base_digest["sample_anchors"] = val[:4] if isinstance(val, list) else []
            case "uncertainties":
                base_digest["full_artifact"] = "anomaly-report.json"
                base_digest["total_uncertainties"] = len(bundle.uncertainties)
                base_digest["explicit_unreported_count"] = len(bundle.explicit_unreported_conditions)
                base_digest["sample_uncertainties"] = [u.to_dict() for u in bundle.uncertainties[:4]]
            case "claims":
                base_digest["full_artifact"] = "synthesis-report.md"
                base_digest["claims_count"] = len(val) if isinstance(val, list) else 1
                base_digest["sample_claims"] = val[:3] if isinstance(val, list) else []
            case _:
                base_digest["full_artifact"] = "synthesis-report.md"
                base_digest["summary"] = cut_word_boundary(bundle.executive_summary, 220)
                base_digest["pairs_audited"] = len(bundle.pair_audits)
                base_digest["noncomparable_pairs"] = noncomp_pairs
                base_digest["blocking_axes_counts"] = dict(blocking_counts)
        return base_digest

    @classmethod
    def _tighten_extreme_payload(
        cls,
        work: dict[str, Any],
        protected_keys: set[str],
        bundle: SynthesisBundle,
        byte_limit: int,
    ) -> None:
        if isinstance(work.get("document_manifest"), list) and len(work["document_manifest"]) > 4:
            work["document_manifest"] = [
                {"source_document_id": m.source_document_id, "readable": m.readable, "paragraphs": m.paragraph_count}
                for m in bundle.manifest
            ]

        if isinstance(work.get("noncomparable_conditions"), dict):
            work["noncomparable_conditions"] = {
                "pooling_decision": bundle.pooling_decision,
                "blocked_pairs_count": sum(1 for a in bundle.pair_audits if not a.allow_quantitative_pooling),
                "explicit_unreported_count": len(bundle.explicit_unreported_conditions),
                "sample_unreported": [
                    {"source_document_id": x.get("source_document_id"), "topic": x.get("topic")}
                    for x in bundle.explicit_unreported_conditions[:6]
                ],
                "full_artifact": "comparability-audit.json",
            }

        if isinstance(work.get("conflict_attribution"), list) and len(work["conflict_attribution"]) > 3:
            cat_counts = Counter(c.category.value for c in bundle.conflicts)
            work["conflict_attribution"] = {
                "total_conflicts": len(bundle.conflicts),
                "category_counts": dict(cat_counts),
                "sample_pairs": [
                    {"pair": list(c.documents), "category": c.category.value}
                    for c in bundle.conflicts[:3]
                ],
                "full_artifact": "conflict-analysis.json",
            }

        for list_cap in (6, 4, 2):
            if len(cls._dump_compact(work)) <= byte_limit:
                return
            for key in ("evidence", "uncertainty", "change_log"):
                if isinstance(work.get(key), list) and len(work[key]) > list_cap:
                    work[key] = work[key][:list_cap]
            cls._trim_collections_word_safe(work, list_cap=list_cap, str_cap=110)

        must_keep = protected_keys | {
            "case_id",
            "status",
            "status_reason",
            "deliverables",
            "verification",
            "evidence",
            "uncertainty",
            "uncertainties",
        }
        for key in list(work.keys()):
            if len(cls._dump_compact(work)) <= byte_limit:
                return
            if key not in must_keep:
                work.pop(key, None)

    @classmethod
    def _trim_strings_word_safe(cls, node: Any, quote_cap: int, text_cap: int) -> None:
        match node:
            case dict() as mapping:
                for k, v in list(mapping.items()):
                    if isinstance(v, str):
                        if k.lower() in QUOTE_KEYS:
                            mapping[k] = cut_raw_prefix_word_boundary(v, quote_cap)
                        elif len(v) > text_cap:
                            mapping[k] = cut_word_boundary(v, text_cap)
                    else:
                        cls._trim_strings_word_safe(v, quote_cap, text_cap)
            case list() as seq:
                for idx, item in enumerate(seq):
                    if isinstance(item, str) and len(item) > text_cap:
                        seq[idx] = cut_word_boundary(item, text_cap)
                    else:
                        cls._trim_strings_word_safe(item, quote_cap, text_cap)
            case _:
                pass

    @classmethod
    def _trim_collections_word_safe(cls, node: Any, list_cap: int, str_cap: int) -> None:
        match node:
            case dict() as mapping:
                for k, v in list(mapping.items()):
                    if k in ("document_ids", "deliverables", "comparable_subsets", "card_ids"):
                        continue
                    if isinstance(v, list):
                        if len(v) > list_cap:
                            mapping[k] = v[:list_cap]
                        for item in mapping[k]:
                            cls._trim_collections_word_safe(item, list_cap, str_cap)
                    elif isinstance(v, dict):
                        cls._trim_collections_word_safe(v, list_cap, str_cap)
                    elif isinstance(v, str) and len(v) > str_cap:
                        if k.lower() in QUOTE_KEYS:
                            mapping[k] = cut_raw_prefix_word_boundary(v, str_cap)
                        else:
                            mapping[k] = cut_word_boundary(v, str_cap)
            case list() as seq:
                for item in seq:
                    cls._trim_collections_word_safe(item, list_cap, str_cap)
            case _:
                pass
