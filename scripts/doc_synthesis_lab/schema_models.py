"""Typed domain schema for multi-document comparison, 6-axis auditing and reconciliation."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


def cut_word_boundary(text: str, limit: int) -> str:
    """Shorten text to <= limit chars without splitting a word or appending ellipses."""
    cleaned = " ".join(str(text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    window = cleaned[:limit]
    cut_pos = max(window.rfind(" "), window.rfind(";"), window.rfind(","))
    if cut_pos >= max(16, limit // 2):
        return window[:cut_pos].rstrip(" ,;:")
    return window.rstrip(" ,;:")


def cut_raw_prefix_word_boundary(raw_text: str, limit: int) -> str:
    """Return an exact verbatim prefix of raw_text (<= limit chars) broken cleanly on a word boundary."""
    stripped = str(raw_text or "").strip()
    if len(stripped) <= limit:
        return stripped
    window = stripped[:limit]
    ws = window.rfind(" ")
    if ws >= max(16, limit // 2):
        return window[:ws].rstrip(" ,;:")
    return window.rstrip(" ,;:")


class ReportingState(str, Enum):
    REPORTED = "reported"
    NOT_REPORTED = "not_reported"
    NOT_APPLICABLE = "not_applicable"


class AxisVerdict(str, Enum):
    COMPARABLE = "comparable"
    NEEDS_CONFIRMATION = "needs_confirmation"
    NONCOMPARABLE = "noncomparable"
    NOT_REPORTED = "not_reported"


class ConflictCategory(str, Enum):
    CONSISTENT = "consistent"
    METHODOLOGICAL_CONDITION_GAP = "methodological_condition_gap"
    METRIC_UNIT_INCOMMENSURABILITY = "metric_unit_incommensurability"
    SAMPLE_MATERIAL_HETEROGENEITY = "sample_material_heterogeneity"
    UNREPORTED_PARAMETER_CONFOUNDING = "unreported_parameter_confounding"
    UNRESOLVED_EMPIRICAL_CONTRADICTION = "unresolved_empirical_contradiction"


class RunStatus(str, Enum):
    ANSWERED = "answered"
    PARTIAL = "partial"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    INPUT_ERROR = "input_error"


VALID_STATUS_STRINGS: frozenset[str] = frozenset(s.value for s in RunStatus)

_STATUS_ALIAS_MAP: dict[str, RunStatus] = {
    "answered": RunStatus.ANSWERED,
    "complete": RunStatus.ANSWERED,
    "completed": RunStatus.ANSWERED,
    "ok": RunStatus.ANSWERED,
    "success": RunStatus.ANSWERED,
    "partial": RunStatus.PARTIAL,
    "incomplete": RunStatus.PARTIAL,
    "degraded": RunStatus.PARTIAL,
    "skipped": RunStatus.PARTIAL,
    "insufficient_evidence": RunStatus.INSUFFICIENT_EVIDENCE,
    "unsupported": RunStatus.INSUFFICIENT_EVIDENCE,
    "unanswered": RunStatus.INSUFFICIENT_EVIDENCE,
    "not_reported": RunStatus.INSUFFICIENT_EVIDENCE,
    "not_found": RunStatus.INSUFFICIENT_EVIDENCE,
    "unknown": RunStatus.INSUFFICIENT_EVIDENCE,
    "input_error": RunStatus.INPUT_ERROR,
    "error": RunStatus.INPUT_ERROR,
    "failed": RunStatus.INPUT_ERROR,
    "failure": RunStatus.INPUT_ERROR,
}


def normalize_run_status(raw: Any) -> tuple[RunStatus, str | None]:
    """Coerce any status value onto the strict 4-value contract vocabulary."""
    if isinstance(raw, RunStatus):
        return raw, None
    token = str(raw or "").strip()
    if token in VALID_STATUS_STRINGS:
        return RunStatus(token), None
    mapped = _STATUS_ALIAS_MAP.get(token.lower())
    if mapped is not None:
        return mapped, f"status '{token}' normalized to contract enum '{mapped.value}'"
    return RunStatus.PARTIAL, f"unrecognized status '{token}' normalized to 'partial'"


@dataclass(frozen=True, slots=True)
class FieldDefinition:
    key: str
    title: str
    scope: str


COMMON_FIELD_SPECS: tuple[FieldDefinition, ...] = (
    FieldDefinition("research_object", "Research Object", "Target system, material, pollutant, cohort or question"),
    FieldDefinition("data_source", "Data & Sample Source", "Dataset/sample provenance, cohort size n and replicates"),
    FieldDefinition("method_setting", "Method & Protocol", "Material/model setup, catalyst loading, synthesis or baseline"),
    FieldDefinition("experimental_condition", "Experimental Conditions", "Concentration, temperature, irradiation, duration or regime"),
    FieldDefinition("evaluation_metric", "Evaluation Metric", "Primary endpoint definition, numerical value, unit and control"),
    FieldDefinition("main_conclusion", "Main Conclusion", "Reported direction, magnitude and conditional scope qualifiers"),
    FieldDefinition("limitation", "Limitations & Gaps", "Author-stated caveats and explicitly omitted/unreported items"),
)


@dataclass(frozen=True, slots=True)
class AxisDefinition:
    axis_id: str
    universal_dimension: str
    gate_rule: str


CANONICAL_AXES: tuple[AxisDefinition, ...] = (
    AxisDefinition("task", "study_design_and_objective", "Studies must address an aligned scientific task/mechanism"),
    AxisDefinition("metric", "measurement_metric_definition", "Endpoints must share an equivalent estimator definition"),
    AxisDefinition("units", "unit_and_normalization_scale", "Units must match directly or share an exact physical conversion"),
    AxisDefinition("material", "material_population_sample", "Primary material/cohort/sample identity must align"),
    AxisDefinition("pollutant", "target_substrate_or_dataset", "Target dye, pollutant, electrolyte or benchmark must match"),
    AxisDefinition("budget", "protocol_baseline_timepoint_budget", "Dosage, temperature, light/timepoint and statistical basis must align"),
)

AXIS_LOOKUP: dict[str, AxisDefinition] = {item.axis_id: item for item in CANONICAL_AXES}


@dataclass(slots=True)
class ParagraphRecord:
    paragraph_id: str
    source_document_id: str
    filename: str
    locator: str
    raw_text: str
    section_hint: str = ""

    def to_brief_dict(self, quote_limit: int = 220) -> dict[str, Any]:
        snippet = cut_raw_prefix_word_boundary(self.raw_text, quote_limit)
        return {
            "paragraph_id": self.paragraph_id,
            "source_document_id": self.source_document_id,
            "locator": self.locator,
            "verbatim_quote": snippet,
        }


@dataclass(slots=True)
class ManifestDoc:
    source_document_id: str
    filename: str
    rel_path: str
    declared_in_workorder: bool
    readable: bool
    char_count: int = 0
    paragraph_count: int = 0
    extraction_backend: str = "utf8"
    issue: str = ""
    title: str = ""
    content_sha12: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "source_document_id": self.source_document_id,
            "filename": self.filename,
            "declared_in_workorder": self.declared_in_workorder,
            "readable": self.readable,
            "char_count": self.char_count,
            "paragraph_count": self.paragraph_count,
            "extraction_backend": self.extraction_backend,
        }
        if self.title:
            payload["title"] = self.title
        if self.issue:
            payload["issue"] = self.issue
        if self.content_sha12:
            payload["content_sha12"] = self.content_sha12
        return payload


@dataclass(slots=True)
class EvidenceSpan:
    source_document_id: str
    paragraph_id: str
    locator: str
    verbatim_quote: str
    match_score: float = 1.0
    verified: bool = True

    def to_dict(self, quote_cap: int = 240) -> dict[str, Any]:
        q = cut_raw_prefix_word_boundary(self.verbatim_quote, quote_cap)
        return {
            "source_document_id": self.source_document_id,
            "paragraph_id": self.paragraph_id,
            "locator": self.locator,
            "verbatim_quote": q,
            "match_score": round(self.match_score, 3),
            "verified": self.verified,
        }


@dataclass(slots=True)
class FieldEntry:
    field_name: str
    reporting_state: ReportingState
    value: Any
    unit: str | None = None
    anchor: EvidenceSpan | None = None
    note: str = ""
    attributes: dict[str, Any] = field(default_factory=dict)

    def to_dict(self, quote_cap: int = 220) -> dict[str, Any]:
        # Enforce strict 3-state separation: not_reported / not_applicable MUST keep value=None (never 0)
        resolved_val = None if self.reporting_state is not ReportingState.REPORTED else self.value
        row: dict[str, Any] = {
            "field": self.field_name,
            "reporting_state": self.reporting_state.value,
            "value": resolved_val,
            "unit": self.unit,
        }
        if self.anchor is not None:
            row["source_document_id"] = self.anchor.source_document_id
            row["paragraph_id"] = self.anchor.paragraph_id
            row["locator"] = self.anchor.locator
            row["verbatim_quote"] = cut_raw_prefix_word_boundary(self.anchor.verbatim_quote, quote_cap)
            row["match_score"] = round(self.anchor.match_score, 3)
        if self.note:
            row["note"] = self.note
        if self.attributes:
            row["attributes"] = self.attributes
        return row


@dataclass(slots=True)
class PaperRecord:
    source_document_id: str
    filename: str
    title: str
    fields: dict[str, FieldEntry]
    signals: dict[str, Any]
    unreported_statements: list[dict[str, Any]] = field(default_factory=list)

    def to_matrix_row(self, quote_cap: int = 200) -> dict[str, Any]:
        return {
            "source_document_id": self.source_document_id,
            "filename": self.filename,
            "title": self.title,
            "fields": {k: v.to_dict(quote_cap=quote_cap) for k, v in self.fields.items()},
            "unreported_count": sum(
                1 for cell in self.fields.values() if cell.reporting_state is ReportingState.NOT_REPORTED
            ),
        }


@dataclass(slots=True)
class AxisJudgment:
    axis: str
    universal_dimension: str
    verdict: AxisVerdict
    doc_a_summary: Any
    doc_b_summary: Any
    rationale: str
    anchors: list[EvidenceSpan] = field(default_factory=list)

    def to_dict(self, quote_cap: int = 180) -> dict[str, Any]:
        return {
            "axis": self.axis,
            "universal_dimension": self.universal_dimension,
            "verdict": self.verdict.value,
            "doc_a_value": self.doc_a_summary,
            "doc_b_value": self.doc_b_summary,
            "rationale": self.rationale,
            "anchors": [a.to_dict(quote_cap=quote_cap) for a in self.anchors[:2]],
        }


@dataclass(slots=True)
class PairAudit:
    doc_a: str
    doc_b: str
    overall_verdict: AxisVerdict
    allow_quantitative_pooling: bool
    blocking_axes: list[str]
    caution_axes: list[str]
    axes: dict[str, AxisJudgment]
    summary: str

    def to_dict(self, quote_cap: int = 180) -> dict[str, Any]:
        return {
            "pair": [self.doc_a, self.doc_b],
            "overall_verdict": self.overall_verdict.value,
            "allow_quantitative_pooling": self.allow_quantitative_pooling,
            "blocking_axes": list(self.blocking_axes),
            "caution_axes": list(self.caution_axes),
            "summary": self.summary,
            "axes": {k: v.to_dict(quote_cap=quote_cap) for k, v in self.axes.items()},
        }


@dataclass(slots=True)
class PoolingRegistryEntry:
    source_document_id: str
    disposition: str
    subset_id: str | None
    blocking_axes: list[str]
    caution_axes: list[str]
    rationale: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_document_id": self.source_document_id,
            "disposition": self.disposition,
            "subset_id": self.subset_id,
            "blocking_axes": list(self.blocking_axes),
            "caution_axes": list(self.caution_axes),
            "rationale": self.rationale,
        }


@dataclass(slots=True)
class ConflictItem:
    conflict_id: str
    documents: list[str]
    category: ConflictCategory
    severity: str
    explanation: str
    divergent_axes: list[str]
    doc_positions: dict[str, Any]
    anchors: list[EvidenceSpan] = field(default_factory=list)

    def to_dict(self, quote_cap: int = 180) -> dict[str, Any]:
        return {
            "conflict_id": self.conflict_id,
            "documents": list(self.documents),
            "category": self.category.value,
            "severity": self.severity,
            "divergent_axes": list(self.divergent_axes),
            "explanation": self.explanation,
            "doc_positions": self.doc_positions,
            "anchors": [a.to_dict(quote_cap=quote_cap) for a in self.anchors[:3]],
        }


@dataclass(slots=True)
class EvidenceCardItem:
    card_id: str
    source_document_id: str
    topic: str
    claim: str
    conditions: dict[str, Any]
    reporting_gaps: list[str]
    anchors: list[EvidenceSpan] = field(default_factory=list)

    def to_dict(self, quote_cap: int = 180) -> dict[str, Any]:
        return {
            "card_id": self.card_id,
            "source_document_id": self.source_document_id,
            "topic": self.topic,
            "claim": self.claim,
            "conditions": self.conditions,
            "reporting_gaps": list(self.reporting_gaps),
            "anchors": [a.to_dict(quote_cap=quote_cap) for a in self.anchors[:3]],
        }


@dataclass(slots=True)
class TableRowRecord:
    row_index: int
    cells: list[str]
    raw_line: str
    line_start: int
    paragraph_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "row_index": self.row_index,
            "cells": list(self.cells),
            "line_start": self.line_start,
            "paragraph_id": self.paragraph_id,
        }


@dataclass(slots=True)
class ExtractedTable:
    table_id: str
    source_document_id: str
    kind: str
    caption: str
    header: list[str]
    rows: list[TableRowRecord]
    line_start: int

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "table_id": self.table_id,
            "source_document_id": self.source_document_id,
            "kind": self.kind,
            "caption": cut_word_boundary(self.caption, 140),
            "header": list(self.header),
            "row_count": len(self.rows),
            "line_start": self.line_start,
        }


@dataclass(slots=True)
class CustomFieldRecord:
    field_id: str
    requested: str
    field_status: str
    answer_status: str
    value: Any
    unit: str = ""
    statistic: str = ""
    condition: str = ""
    comparator: str = ""
    source_document_id: str = ""
    paragraph_id: str = ""
    verbatim_quote: str = ""
    location: dict[str, Any] = field(default_factory=dict)
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "field_id": self.field_id,
            "requested": self.requested,
            "field_status": self.field_status,
            "answer_status": self.answer_status,
            "value": None if self.field_status == "not_reported" else self.value,
            "unit": self.unit,
            "statistic": self.statistic,
            "condition": self.condition,
            "comparator": self.comparator,
            "source_document_id": self.source_document_id,
            "paragraph_id": self.paragraph_id,
            "quote": cut_raw_prefix_word_boundary(self.verbatim_quote, 220),
            "location": dict(self.location),
        }
        if self.note:
            out["note"] = self.note
        return out


@dataclass(slots=True)
class UncertaintyNote:
    kind: str
    item: str
    detail: str
    resolution: str
    documents: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "kind": self.kind,
            "item": self.item,
            "detail": self.detail,
            "resolution": self.resolution,
        }
        if self.documents:
            out["documents"] = list(self.documents)
        return out


@dataclass(slots=True)
class ContractFieldSpec:
    key: str
    raw_spec: Any
    is_path: bool
    semantic_role: str


@dataclass(slots=True)
class SynthesisBundle:
    case_id: str
    question: str
    requested_axes: list[str]
    manifest: list[ManifestDoc]
    papers: list[PaperRecord]
    pair_audits: list[PairAudit]
    comparable_subsets: list[list[str]]
    pooling_decision: str
    conflicts: list[ConflictItem]
    evidence_cards: list[EvidenceCardItem]
    uncertainties: list[UncertaintyNote]
    executive_summary: str
    status: RunStatus
    status_reason: str
    multi_doc_required: bool
    explicit_unreported_conditions: list[dict[str, Any]] = field(default_factory=list)
    pooling_registry: list[PoolingRegistryEntry] = field(default_factory=list)
    extracted_tables: list[ExtractedTable] = field(default_factory=list)
    custom_target_fields: list[CustomFieldRecord] = field(default_factory=list)
    table_conflicts: list[dict[str, Any]] = field(default_factory=list)
    value_conflicts: list[dict[str, Any]] = field(default_factory=list)
    preserved_anchors: list[dict[str, Any]] = field(default_factory=list)
    coverage_info: dict[str, Any] = field(default_factory=dict)
    open_questions: list[str] = field(default_factory=list)
    workorder_requested_fields: list[str] = field(default_factory=list)
    verification_stats: dict[str, Any] = field(default_factory=dict)
