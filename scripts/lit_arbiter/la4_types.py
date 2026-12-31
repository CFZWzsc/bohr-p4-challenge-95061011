"""Immutable data structures, taxonomy constants, and sanitization helpers for Wave-4.5 synthesis."""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, NamedTuple

COMMON_FIELD_ORDER: tuple[str, ...] = (
    "object_or_material",
    "pollutant_or_target",
    "dataset_or_sample",
    "method_and_protocol",
    "experimental_conditions_and_budget",
    "metric_and_units",
    "main_finding_and_limitations",
)

AXIS_KEYS: tuple[str, ...] = (
    "task",
    "metric",
    "unit",
    "material",
    "pollutant",
    "budget",
)

AXIS_ALIAS_MAP: dict[str, str] = {
    "units": "unit",
    "unit": "unit",
    "task": "task",
    "metric": "metric",
    "material": "material",
    "pollutant": "pollutant",
    "budget": "budget",
}

VERDICT_DIRECT = "directly_comparable"
VERDICT_CONDITIONAL = "conditionally_comparable_after_normalization"
VERDICT_NONCOMP = "non_comparable_apples_to_oranges"

VALID_PAIR_VERDICTS: frozenset[str] = frozenset({
    VERDICT_DIRECT,
    VERDICT_CONDITIONAL,
    VERDICT_NONCOMP,
})

VALID_REPORTING_STATES: frozenset[str] = frozenset({
    "reported",
    "not_reported",
    "not_applicable",
    "ambiguous",
})

VALID_CONFLICT_CATEGORIES: frozenset[str] = frozenset({
    "metric_unit_incommensurability",
    "sample_material_heterogeneity",
    "methodological_condition_gap",
    "unreported_parameter_confounding",
    "unresolved_empirical_contradiction",
    "aligned_within_comparable_axes",
})

FORBIDDEN_RESIDUE_TOKENS: tuple[str, ...] = (
    "\u3010\u5f85\u7cbe\u8bd1\u951a\u70b9\u3011",
    "baseline_scaffold",
    "No defect-driven entries",
    '"c11_state":"fallback"',
    "c11_state",
)

WORK_MANIFEST_NAME = "la4_workorder_manifest.md"
WORK_CHUNK_PREFIX = "la4_paper_chunk_"
WORK_CTX_NAME = "la4_arbiter_ctx.json"
WORK_ENRICHMENT_NAME = "la4_enrichment.json"
WORK_AXES_NAME = "la4_axes_matrix.json"
WORK_CONFLICTS_NAME = "la4_conflicts_claims.json"
WORK_MATRIX_NAME = "la4_comparability_matrix.json"
WORK_REPORT_NAME = "la4_synthesis_report.md"

MAX_CHUNK_UTF8 = 5800
MAX_MANIFEST_UTF8 = 6400
MAX_RESULT_UTF8 = 19000

_WIN_PATH_RX = re.compile(r"[A-Za-z]:[\\/][^\s\"'<>|,\]]+")
_NIX_PATH_RX = re.compile(r"/(?:home|Users|mnt|Volumes|var/folders|tmp/[A-Za-z0-9_]+)[^\s\"'<>|,\]]*")
_TRAIL_DOTS_RX = re.compile(r"(?:\.{2,}|\u2026)+\s*$")
_QUOTE_TRANSLATE = str.maketrans({
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2013": "-",
    "\u2014": "-",
    "\u2212": "-",
    "\u3000": " ",
})


class PassageSpan(NamedTuple):
    paragraph_id: str
    global_id: str
    source_document_id: str
    filename: str
    ordinal: int
    body: str
    section: str
    line_start: int
    line_end: int
    page_num: int | None


class GridCell(NamedTuple):
    table_id: str
    source_document_id: str
    filename: str
    row_idx: int
    col_idx: int
    header: str
    row_key: str
    text: str
    line_no: int
    paragraph_id: str


class GridTable(NamedTuple):
    table_id: str
    source_document_id: str
    filename: str
    flavor: str
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    row_lines: tuple[int, ...]
    line_start: int
    cells: tuple[GridCell, ...]


class SourcePaper(NamedTuple):
    source_document_id: str
    filename: str
    rel_path: str
    format_tag: str
    digest: str
    parse_status: str
    raw_text: str
    passages: tuple[PassageSpan, ...]
    tables: tuple[GridTable, ...]
    warnings: tuple[str, ...]
    duplicate_of: str

    @property
    def is_readable(self) -> bool:
        return self.parse_status == "ok" and len(self.passages) > 0


class ContractSpec(NamedTuple):
    key: str
    expects_path: bool
    role: str
    description: str = ""


class HarvestSnapshot(NamedTuple):
    case_id: str
    case_found: bool
    case_label: str
    input_label: str
    instruction: str
    contract_specs: tuple[ContractSpec, ...]
    workorder: dict[str, Any]
    target_fields: tuple[dict[str, str], ...]
    papers: tuple[SourcePaper, ...]
    missing_docs: tuple[dict[str, str], ...]
    duplicates: tuple[dict[str, Any], ...]
    table_discrepancies: tuple[dict[str, Any], ...]
    warnings: tuple[str, ...]
    multi_doc_required: bool


def squeeze_spaces(raw: Any) -> str:
    return " ".join(str(raw or "").split())


def norm_match_text(raw: Any) -> str:
    folded = squeeze_spaces(raw).lower().translate(_QUOTE_TRANSLATE)
    return " ".join(folded.replace("\ufb01", "fi").replace("\ufb02", "fl").split())


def slice_verbatim(raw: Any, limit: int = 220) -> str:
    cleaned = _TRAIL_DOTS_RX.sub("", squeeze_spaces(raw)).strip()
    if len(cleaned) <= limit:
        return cleaned
    head = cleaned[:limit]
    cut = head.rfind(" ")
    trimmed = head[:cut] if cut >= (limit * 55 // 100) else head
    return _TRAIL_DOTS_RX.sub("", trimmed.rstrip(" ,;:-")).strip()


def slice_sentence(raw: Any, limit: int = 750) -> str:
    cleaned = _TRAIL_DOTS_RX.sub("", squeeze_spaces(raw)).strip()
    if len(cleaned) <= limit:
        return cleaned
    window = cleaned[:limit]
    floor = limit * 45 // 100
    best = max((window.rfind(sep) for sep in (". ", "\u3002", "; ", "! ", "? ")), default=-1)
    if best >= floor:
        return window[: best + 1].strip()
    return slice_verbatim(cleaned, limit)


def slice_semicolons(raw: Any, limit: int = 160) -> str:
    cleaned = _TRAIL_DOTS_RX.sub("", squeeze_spaces(raw)).strip()
    if len(cleaned) <= limit:
        return cleaned
    parts: list[str] = []
    depth = 0
    cursor = 0
    for idx, ch in enumerate(cleaned):
        depth = depth + 1 if ch == "(" else (depth - 1 if ch == ")" and depth > 0 else depth)
        if ch == ";" and depth == 0:
            piece = cleaned[cursor:idx].strip()
            if piece:
                parts.append(piece)
            cursor = idx + 1
    rem = cleaned[cursor:].strip()
    if rem:
        parts.append(rem)
    kept: list[str] = []
    total = 0
    for item in parts:
        extra = len(item) + (2 if kept else 0)
        if kept and total + extra > limit:
            break
        kept.append(item)
        total += extra
    return "; ".join(kept) if kept else slice_sentence(cleaned, limit)


def scrub_host_paths(text: str) -> str:
    if not text:
        return ""
    if not (_WIN_PATH_RX.search(text) or _NIX_PATH_RX.search(text)):
        return text

    def _rewrite(hit: re.Match[str]) -> str:
        norm = hit.group(0).replace("\\", "/")
        low = norm.lower()
        for anchor, prefix in (("/output", "/app/output"), ("/work", "/app/work"), ("/input", "/input")):
            if f"{anchor}/" in low or low.endswith(anchor):
                tail = norm.split(anchor, 1)[1].lstrip("/")
                return f"{prefix}/{tail}" if tail else prefix
        tail = norm.rstrip("/").rsplit("/", 1)[-1]
        return f"/app/{tail}" if tail else "/app"

    step1 = _WIN_PATH_RX.sub(_rewrite, text)
    return _NIX_PATH_RX.sub(_rewrite, step1)


def strip_residues(text: str) -> str:
    out = scrub_host_paths(text)
    for bad in FORBIDDEN_RESIDUE_TOKENS:
        if bad in out:
            out = out.replace(bad, "")
    return out


def sanitize_payload(node: Any, field_key: str = "") -> Any:
    if isinstance(node, dict):
        return {str(k): sanitize_payload(v, str(k)) for k, v in node.items()}
    if isinstance(node, list):
        return [sanitize_payload(elem, field_key) for elem in node]
    if isinstance(node, tuple):
        return [sanitize_payload(elem, field_key) for elem in node]
    if isinstance(node, str):
        cleaned = strip_residues(node)
        if field_key in {"quote", "verbatim_quote"}:
            cleaned = cleaned.replace("...", "").replace("\u2026", "").strip()
        return cleaned
    return node


def short_sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()[:12]


def to_compact_json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def atomic_write_bytes(dest: Path, raw: bytes) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    staging = dest.with_name(f".{dest.name}.tmp")
    staging.write_bytes(raw)
    os.replace(staging, dest)
    return len(raw)


def save_compact_json(dest: Path, obj: Any) -> int:
    return atomic_write_bytes(dest, to_compact_json_bytes(obj))


def save_indented_json(dest: Path, obj: Any) -> int:
    rendered = (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return atomic_write_bytes(dest, rendered)


def save_utf8(dest: Path, content: str) -> int:
    return atomic_write_bytes(dest, content.replace("\r\n", "\n").encode("utf-8"))


def load_json_tolerant(path: Path) -> tuple[Any, str]:
    if not path.is_file():
        return None, "missing"
    try:
        body = path.read_text(encoding="utf-8", errors="replace").strip()
        if not body:
            return None, "empty"
        return json.loads(body), ""
    except Exception as exc:
        return None, f"decode_err:{type(exc).__name__}"


def cell_locator_dict(cell: GridCell) -> dict[str, Any]:
    return {
        "table_id": cell.table_id,
        "source_document_id": cell.source_document_id,
        "filename": cell.filename,
        "row_index": cell.row_idx,
        "column_index": cell.col_idx,
        "column_name": cell.header,
        "row_label": cell.row_key,
        "line_no": cell.line_no,
        "paragraph_id": cell.paragraph_id,
        "cell_text": slice_verbatim(cell.text, 120),
    }
