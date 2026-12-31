"""Multi-topology corpus ingestion, guarded PDF/Office/table parsing, and <=6KB chunk emission."""

from __future__ import annotations

import csv
import importlib
import io
import json
import os
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path
from typing import Any

from .la4_types import (
    ContractSpec,
    GridCell,
    GridTable,
    HarvestSnapshot,
    MAX_CHUNK_UTF8,
    PassageSpan,
    SourcePaper,
    WORK_CHUNK_PREFIX,
    cell_locator_dict,
    load_json_tolerant,
    norm_match_text,
    save_utf8,
    scrub_host_paths,
    short_sha,
    slice_verbatim,
)

_CONTROL_FILENAMES: frozenset[str] = frozenset({
    "case.json",
    "input.json",
    "task.md",
    "task.txt",
    "comparison-workorder.json",
    "comparison_workorder.json",
    "workorder.json",
    "corpus-manifest.json",
    "manifest.json",
    "target-fields.json",
    "target_fields.json",
})

_WORKORDER_FILENAMES: tuple[str, ...] = (
    "comparison-workorder.json",
    "comparison_workorder.json",
    "workorder.json",
    "corpus-manifest.json",
    "manifest.json",
)

_TARGET_FIELD_FILENAMES: tuple[str, ...] = (
    "target-fields.json",
    "target_fields.json",
)

_SUPPORTED_SUFFIXES: frozenset[str] = frozenset({
    ".pdf", ".md", ".txt", ".csv", ".tsv", ".json", ".jsonl",
    ".xml", ".html", ".htm", ".tex", ".bib", ".ris", ".yaml", ".yml",
    ".docx", ".xlsx",
})

_MULTI_DOC_PATTERN = re.compile(
    r"(?:\b(?:across\s+papers|multiple\s+papers|multi-document|multi-paper|"
    r"two\s+or\s+more\s+(?:papers|studies|documents)|"
    r"compare\s+(?:multiple|two|three|\d+)\s+(?:papers|studies|documents)|"
    r"cross-paper\s+(?:comparison|synthesis))\b"
    r"|\u591a\u7bc7\u8bba\u6587|\u4e24\u7bc7\u53ca\u4ee5\u4e0a|\u591a\u6587\u6863\u6bd4\u8f83|\u8de8\u8bba\u6587\u5bf9\u6bd4|\u8de8\u6587\u6863\u6bd4\u8f83)",
    re.IGNORECASE,
)

_TEMPLATE_FILE_RX = re.compile(r"\.(?:example|template)\.", re.IGNORECASE)
_TEMPLATE_JSON_STEM_RX = re.compile(r"(?:^|[._-])(?:judge?ment|overlay|example|template)(?:[._-]|$)", re.IGNORECASE)

_PIPE_SEP_RX = re.compile(r"^\s*\|?[\s:|-]+\|[\s:|-]*$")
_TABLE_NUM_RX = re.compile(
    r"([-+]?\d+(?:\.\d+)?)\s*(%|wt%|mg/g|mg/L|g/L|min\^-1|min-1|1/min|h\^-1|s\^-1|"
    r"mA/cm2|mA/cm\^2|mAh/g|S/cm|\u00b0C|\u2103|K|nm|min|h|mV|V|MPa|GPa|bar|eV)?",
    re.IGNORECASE,
)

_ROLE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("change_log", ("provenance_and_changes", "render_and_version_log", "change_log", "modification", "history")),
    ("editable_sources", ("editable_source",)),
    ("evidence_map", ("evidence_map", "content_map", "page_evidence_map")),
    ("compliance_checks", ("compliance_check", "export_check")),
    ("comparison_matrix", ("comparison_matrix", "matrix", "comparison_field", "comparison_table")),
    ("target_fields", ("target_field", "extracted_field")),
    ("comparability_audit", ("comparab", "alignment", "pooling", "audit")),
    ("comparable_subsets", ("subset",)),
    ("noncomparable_conditions", ("noncompar",)),
    ("evidence_cards", ("card",)),
    ("conflict_attribution", ("conflict", "discrepanc", "contradict", "attribution")),
    ("unanswered", ("unanswered", "unanswered_parts")),
    ("uncertainty", ("uncertain", "exception", "limit", "open_question", "human_review", "gap", "anomaly")),
    ("case_id", ("case_id", "case_identifier")),
    ("coverage", ("coverage", "read_scope", "scope")),
    ("preserved", ("preserved", "retained", "unchanged")),
    ("exports", ("export",)),
    ("evidence", ("evidence", "anchor", "locator", "provenance", "citation", "reference")),
    ("claims", ("claim", "conclusion", "finding", "assertion")),
    ("answers", ("answer", "qa")),
    ("synthesis_report", ("synthesis_report", "report", "synthesis", "deliverable")),
    ("summary", ("summary", "overview", "abstract")),
    ("quality", ("quality", "metric", "score", "verification")),
    ("tables", ("table",)),
    ("metadata", ("metadata",)),
    ("result_overview", ("result",)),
)


def classify_contract_role(key: str) -> str:
    low = (key or "").strip().lower()
    if low in {"status", "case_status", "answer_status", "state"} or "status_reason" in low:
        return "status"
    if low in {"source", "sources"}:
        return "sources"
    for role, cues in _ROLE_RULES:
        if any(cue in low for cue in cues):
            return role
    return "generic"


def parse_contract_specs(case_obj: dict[str, Any]) -> tuple[ContractSpec, ...]:
    raw = case_obj.get("output_contract")
    if isinstance(raw, dict) and isinstance(raw.get("properties"), dict):
        raw = raw["properties"]

    entries: list[tuple[str, Any]] = []
    if isinstance(raw, dict):
        entries = [(str(k).strip(), v) for k, v in raw.items() if str(k).strip()]
    elif isinstance(raw, list):
        for item in raw:
            if isinstance(item, str) and item.strip():
                entries.append((item.strip(), ""))
            elif isinstance(item, dict):
                nm = item.get("name") or item.get("key") or item.get("field")
                if nm and str(nm).strip():
                    entries.append((str(nm).strip(), item))

    specs: list[ContractSpec] = []
    for k, spec in entries:
        is_path = False
        desc = ""
        if isinstance(spec, dict):
            tag = str(spec.get("type") or spec.get("format") or "").strip().lower()
            is_path = tag in {"path", "file", "filepath", "file_path"}
            desc = slice_verbatim(spec.get("description") or tag or "", 48)
        elif isinstance(spec, str):
            low = spec.strip().lower()
            is_path = low in {"path", "file", "filepath"} or low.startswith("path:")
            desc = slice_verbatim(spec, 48)
        specs.append(ContractSpec(key=k, expects_path=is_path, role=classify_contract_role(k), description=desc))
    return tuple(specs)


def _locate_case(input_spec: Path | None, case_spec: Path | None) -> tuple[dict[str, Any], Path | None, Path | None, list[str]]:
    warns: list[str] = []
    target = case_spec or input_spec
    if target is None:
        return {}, None, None, ["no_input_or_case_supplied"]

    if target.is_file():
        obj, err = load_json_tolerant(target)
        if isinstance(obj, dict):
            return obj, target, target.parent, warns
        warns.append(f"case_unreadable:{target.name}:{err}")
        return {}, target, target.parent, warns

    if not target.is_dir():
        warns.append(f"input_dir_missing:{target.name}")
        return {}, None, None, warns

    for direct_name in ("case.json", "input.json"):
        cand = target / direct_name
        if cand.is_file():
            obj, err = load_json_tolerant(cand)
            if isinstance(obj, dict):
                return obj, cand, target, warns
            warns.append(f"case_unreadable:{cand.name}:{err}")

    nested: list[Path] = []
    for dp, dns, fns in os.walk(target):
        dns[:] = sorted(d for d in dns if d not in {"__pycache__", ".git", ".venv"})
        for fn in sorted(fns):
            if fn.lower() in {"case.json", "input.json"}:
                nested.append(Path(dp) / fn)

    nested.sort(key=lambda p: (0 if p.name.lower() == "case.json" else 1, len(p.parts), str(p)))
    for cand in nested:
        obj, err = load_json_tolerant(cand)
        if isinstance(obj, dict):
            return obj, cand, cand.parent, warns
        warns.append(f"nested_case_unreadable:{cand.name}:{err}")

    warns.append("case_json_absent")
    return {}, None, target, warns


def _load_instruction(root: Path | None, case_obj: dict[str, Any]) -> str:
    blocks: list[str] = []
    for field in ("task_instruction", "instruction", "question", "prompt", "task"):
        val = case_obj.get(field)
        if isinstance(val, str) and val.strip():
            blocks.append(val.strip())
            break
    if root and root.is_dir():
        for fname in ("task.md", "task.txt"):
            fp = root / fname
            if fp.is_file():
                txt = fp.read_text(encoding="utf-8", errors="replace").strip()
                if txt and txt not in blocks:
                    blocks.append(txt)
                break
    return "\n\n".join(blocks)


def _load_workorder(root: Path | None, case_obj: dict[str, Any], warns: list[str]) -> dict[str, Any]:
    for key in ("comparison_workorder", "workorder", "comparison-workorder"):
        if isinstance(case_obj.get(key), dict):
            return dict(case_obj[key])
    if not (root and root.is_dir()):
        return {}
    for nm in _WORKORDER_FILENAMES:
        fp = root / nm
        if fp.is_file():
            obj, err = load_json_tolerant(fp)
            if isinstance(obj, dict):
                return obj
            warns.append(f"workorder_invalid:{nm}:{err}")
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d not in {"__pycache__", ".git", ".venv"})
        for fn in sorted(fns):
            if fn.lower() in _WORKORDER_FILENAMES:
                obj, err = load_json_tolerant(Path(dp) / fn)
                if isinstance(obj, dict):
                    return obj
                warns.append(f"workorder_invalid:{fn}:{err}")
    return {}


def _load_target_fields(root: Path | None, case_obj: dict[str, Any], workorder: dict[str, Any]) -> tuple[dict[str, str], ...]:
    raw: Any = case_obj.get("target_fields") or workorder.get("target_fields") or workorder.get("fields")
    if raw is None and root and root.is_dir():
        for nm in _TARGET_FIELD_FILENAMES:
            fp = root / nm
            if fp.is_file():
                obj, _ = load_json_tolerant(fp)
                if obj is not None:
                    raw = obj
                    break
    if isinstance(raw, dict):
        raw = raw.get("fields") or raw.get("target_fields") or raw.get("items") or [
            {"field_id": str(k), "description": str(v)} for k, v in raw.items()
        ]
    out: list[dict[str, str]] = []
    if isinstance(raw, list):
        for idx, elem in enumerate(raw, start=1):
            if isinstance(elem, str) and elem.strip():
                out.append({"field_id": elem.strip(), "description": elem.strip(), "expected_unit": ""})
            elif isinstance(elem, dict):
                fid = str(elem.get("field_id") or elem.get("id") or elem.get("name") or f"TF{idx:02d}").strip()
                desc = str(elem.get("description") or elem.get("label") or elem.get("question") or fid).strip()
                unit = str(elem.get("unit") or elem.get("expected_unit") or "").strip()
                out.append({"field_id": fid, "description": desc, "expected_unit": unit})
    return tuple(out)


def _declared_doc_list(workorder: dict[str, Any]) -> list[dict[str, str]]:
    raw = workorder.get("documents") or workorder.get("papers") or workorder.get("corpus") or workorder.get("sources") or []
    result: list[dict[str, str]] = []
    if not isinstance(raw, list):
        return result
    for idx, item in enumerate(raw, start=1):
        if isinstance(item, str) and item.strip():
            result.append({"source_document_id": Path(item.strip()).stem, "filename": item.strip()})
        elif isinstance(item, dict):
            fn = str(item.get("filename") or item.get("file") or item.get("path") or "").strip()
            did = str(
                item.get("source_document_id")
                or item.get("document_id")
                or item.get("doc_id")
                or item.get("paper_id")
                or item.get("id")
                or (Path(fn).stem if fn else f"PAPER-{idx:02d}")
            ).strip()
            result.append({"source_document_id": did, "filename": fn})
    return result


def _inline_doc_list(case_obj: dict[str, Any]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for bucket in ("documents", "papers", "materials", "corpus"):
        arr = case_obj.get(bucket)
        if not isinstance(arr, list):
            continue
        for idx, item in enumerate(arr, start=1):
            if not isinstance(item, dict):
                continue
            body = item.get("text") or item.get("content") or item.get("body")
            if not body and isinstance(item.get("paragraphs"), list):
                body = "\n\n".join(str(x) for x in item["paragraphs"] if str(x).strip())
            if isinstance(body, str) and body.strip():
                did = str(
                    item.get("source_document_id")
                    or item.get("document_id")
                    or item.get("id")
                    or f"INLINE-{idx:02d}"
                ).strip()
                fn = str(item.get("filename") or f"{did}.md").strip()
                rows.append({"source_document_id": did, "filename": fn, "text": body.strip()})
    return rows


def _collect_candidate_files(root: Path | None, case_path: Path | None) -> list[Path]:
    if root is None or not root.is_dir():
        return []
    resolved_case = case_path.resolve() if case_path and case_path.exists() else None
    hits: list[Path] = []
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d not in {"__pycache__", ".git", ".venv"})
        for fn in sorted(fns):
            fp = Path(dp) / fn
            low = fn.lower()
            if resolved_case is not None and fp.resolve() == resolved_case:
                continue
            if low in _CONTROL_FILENAMES:
                continue
            if low.startswith("la4_") and low.endswith((".json", ".md")):
                continue
            if _TEMPLATE_FILE_RX.search(low):
                continue
            if fp.suffix.lower() == ".json" and _TEMPLATE_JSON_STEM_RX.search(fp.stem.lower()):
                continue
            if fp.suffix.lower() in _SUPPORTED_SUFFIXES:
                hits.append(fp)
    return sorted(hits)


def _stdlib_pdf_extract(raw: bytes) -> str:
    pieces: list[str] = []
    for hit in re.finditer(rb"stream\r?\n(.*?)endstream", raw, re.DOTALL):
        payload = hit.group(1)
        try:
            decoded = zlib.decompress(payload).decode("latin-1", errors="replace")
        except Exception:
            decoded = payload.decode("latin-1", errors="replace")
        literals = re.findall(r"\((?:\\.|[^()\\]){2,}\)", decoded)
        if literals:
            line = " ".join(
                tok[1:-1].replace("\\(", "(").replace("\\)", ")").replace("\\\\", "\\")
                for tok in literals
            )
            pieces.append(line)
    merged = "\n\n".join(p.strip() for p in pieces if p.strip())
    return re.sub(r"[ \t]{2,}", " ", merged).strip()


def _extract_pdf(fp: Path, raw: bytes) -> tuple[str, str, list[str]]:
    warns: list[str] = []
    if not raw.startswith(b"%PDF"):
        return "", "corrupt_pdf", ["invalid_pdf_magic"]
    if b"/Encrypt" in raw[:8192]:
        warns.append("pdf_encrypt_marker")

    for backend in ("fitz", "pypdf", "pdfplumber"):
        try:
            mod = importlib.import_module(backend)
            if backend == "fitz":
                with mod.open(str(fp)) as pdf_doc:
                    if getattr(pdf_doc, "is_encrypted", False):
                        return "", "encrypted_pdf", ["encrypted_pdf"]
                    pages = [pg.get_text("text") for pg in pdf_doc]
            elif backend == "pypdf":
                reader = mod.PdfReader(io.BytesIO(raw))
                if getattr(reader, "is_encrypted", False):
                    return "", "encrypted_pdf", ["encrypted_pdf"]
                pages = [(pg.extract_text() or "").strip() for pg in reader.pages]
            else:
                with mod.open(io.BytesIO(raw)) as pdf_doc:
                    pages = [(pg.extract_text() or "").strip() for pg in pdf_doc.pages]
            joined = "\n\n".join(p.strip() for p in pages if p and p.strip())
            if joined.strip():
                return joined, "ok", warns
        except ImportError:
            continue
        except Exception:
            continue

    if b"/Encrypt" in raw:
        return "", "encrypted_pdf", ["encrypted_pdf_fallback"]
    text = _stdlib_pdf_extract(raw)
    if text:
        warns.append("pdf_stdlib_fallback")
        return text, "ok", warns
    return "", "scanned_no_text_layer", warns + ["no_pdf_text_layer"]


def _extract_docx(raw: bytes) -> tuple[str, str, list[str]]:
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            xml_raw = zf.read("word/document.xml")
        root = ET.fromstring(xml_raw)
        lines = [
            "".join(el.text or "" for el in p.iter() if el.tag.endswith("}t")).strip()
            for p in root.iter()
            if p.tag.endswith("}p")
        ]
        kept = [ln for ln in lines if ln]
        return "\n\n".join(kept), ("ok" if kept else "empty_document"), []
    except Exception as exc:
        return "", "parse_error", [f"docx_err:{type(exc).__name__}"]


def _extract_xlsx(raw: bytes) -> tuple[str, str, list[str]]:
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            shared: list[str] = []
            if "xl/sharedStrings.xml" in zf.namelist():
                sroot = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                shared = [
                    "".join(t.text or "" for t in si.iter() if t.tag.endswith("}t"))
                    for si in sroot.iter()
                    if si.tag.endswith("}si")
                ]
            sheets = sorted(n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
            rows_out: list[str] = []
            for sname in sheets[:6]:
                sroot = ET.fromstring(zf.read(sname))
                for row in sroot.iter():
                    if not row.tag.endswith("}row"):
                        continue
                    vals: list[str] = []
                    for cell in row:
                        if not cell.tag.endswith("}c"):
                            continue
                        ctype = cell.attrib.get("t", "")
                        vnode = next((ch for ch in cell if ch.tag.endswith("}v")), None)
                        if vnode is None or vnode.text is None:
                            vals.append("")
                        elif ctype == "s" and vnode.text.isdigit() and int(vnode.text) < len(shared):
                            vals.append(shared[int(vnode.text)])
                        else:
                            vals.append(vnode.text)
                    if any(v.strip() for v in vals):
                        rows_out.append(" | ".join(vals))
        return "\n".join(rows_out), ("ok" if rows_out else "empty_document"), []
    except Exception as exc:
        return "", "parse_error", [f"xlsx_err:{type(exc).__name__}"]


def _extract_markup(raw_s: str) -> str:
    clean = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw_s, flags=re.I | re.S)
    clean = re.sub(r"</?(?:p|div|tr|li|h[1-6]|br|section|article)[^>]*>", "\n\n", clean, flags=re.I)
    clean = re.sub(r"<[^>]+>", " ", clean)
    return re.sub(r"\n{3,}", "\n\n", clean).strip()


def _extract_json_text(raw_s: str, line_delimited: bool) -> str:
    bucket: list[str] = []

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            for k in ("title", "abstract", "summary", "text", "content", "body", "finding", "conclusion"):
                val = node.get(k)
                if isinstance(val, str) and val.strip():
                    bucket.append(val.strip())
            for k in ("paragraphs", "sections", "entries", "records", "items"):
                sub = node.get(k)
                if isinstance(sub, list):
                    for elem in sub:
                        _walk(elem)
        elif isinstance(node, list):
            for elem in node:
                _walk(elem)
        elif isinstance(node, str) and node.strip():
            bucket.append(node.strip())

    if line_delimited:
        for ln in raw_s.splitlines():
            if not ln.strip():
                continue
            try:
                _walk(json.loads(ln))
            except Exception:
                bucket.append(ln.strip())
    else:
        try:
            _walk(json.loads(raw_s))
        except Exception:
            return raw_s
    return "\n\n".join(bucket) if bucket else raw_s


def segment_text_passages(
    text: str, doc_id: str, filename: str, global_offset: int
) -> tuple[tuple[PassageSpan, ...], int]:
    lines = text.replace("\r\n", "\n").split("\n")
    spans: list[PassageSpan] = []
    acc: list[str] = []
    start_ln = 1
    sec_title = ""
    g_seq = global_offset
    l_seq = 0

    def _commit(end_ln: int) -> None:
        nonlocal g_seq, l_seq, sec_title
        chunk = "\n".join(acc).strip()
        acc.clear()
        if not chunk:
            return
        head = chunk.splitlines()[0].strip()
        if re.match(r"^#{1,6}\s+\S", head):
            sec_title = head.lstrip("#").strip()[:80]
        g_seq += 1
        l_seq += 1
        spans.append(
            PassageSpan(
                paragraph_id=f"p{l_seq:03d}",
                global_id=f"P{g_seq:03d}",
                source_document_id=doc_id,
                filename=filename,
                ordinal=l_seq,
                body=chunk,
                section=sec_title,
                line_start=start_ln,
                line_end=end_ln,
                page_num=None,
            )
        )

    for lno, line in enumerate(lines, start=1):
        if line.strip():
            if not acc:
                start_ln = lno
            acc.append(line)
        elif acc:
            _commit(lno - 1)
    if acc:
        _commit(len(lines))
    return tuple(spans), g_seq


def _paragraph_for_lno(passages: tuple[PassageSpan, ...], lno: int) -> str:
    for p in passages:
        if p.line_start <= lno <= p.line_end:
            return p.paragraph_id
    return passages[0].paragraph_id if passages else "p001"


def _build_grid_cells(
    doc_id: str,
    filename: str,
    passages: tuple[PassageSpan, ...],
    table_id: str,
    headers: tuple[str, ...],
    rows: tuple[tuple[str, ...], ...],
    row_lines: tuple[int, ...],
) -> tuple[GridCell, ...]:
    cells: list[GridCell] = []
    for r_i, (row, lno) in enumerate(zip(rows, row_lines)):
        r_key = row[0] if row else ""
        pid = _paragraph_for_lno(passages, lno)
        for c_i, val in enumerate(row):
            hdr = headers[c_i] if c_i < len(headers) else f"col_{c_i}"
            cells.append(
                GridCell(
                    table_id=table_id,
                    source_document_id=doc_id,
                    filename=filename,
                    row_idx=r_i,
                    col_idx=c_i,
                    header=hdr,
                    row_key=r_key,
                    text=val,
                    line_no=lno,
                    paragraph_id=pid,
                )
            )
    return tuple(cells)


def scan_paper_tables(
    doc_id: str, filename: str, raw_text: str, passages: tuple[PassageSpan, ...], seq_start: int
) -> tuple[tuple[GridTable, ...], list[dict[str, Any]]]:
    lines = raw_text.splitlines()
    ext = Path(filename).suffix.lower()
    tables: list[GridTable] = []
    seq = seq_start

    if ext in {".csv", ".tsv"}:
        delim = "\t" if (ext == ".tsv" or (lines and "\t" in lines[0])) else ","
        parsed: list[tuple[int, tuple[str, ...]]] = []
        for lno, raw_ln in enumerate(lines, start=1):
            if not raw_ln.strip():
                continue
            try:
                cols = next(csv.reader(io.StringIO(raw_ln), delimiter=delim))
            except Exception:
                cols = raw_ln.split(delim)
            clean_cols = tuple(c.strip() for c in cols)
            if len(clean_cols) >= 2:
                parsed.append((lno, clean_cols))
        if len(parsed) >= 2:
            seq += 1
            tid = f"T{seq:02d}"
            hdrs = parsed[0][1]
            drows = tuple(r for _, r in parsed[1:])
            rlines = tuple(ln for ln, _ in parsed[1:])
            cells = _build_grid_cells(doc_id, filename, passages, tid, hdrs, drows, rlines)
            tables.append(GridTable(tid, doc_id, filename, "tsv" if delim == "\t" else "csv", hdrs, drows, rlines, parsed[0][0], cells))
    else:
        idx = 0
        limit = len(lines)
        while idx < limit - 1:
            if lines[idx].count("|") >= 2 and "-" in lines[idx + 1] and _PIPE_SEP_RX.match(lines[idx + 1]):
                hdrs = tuple(p.strip() for p in lines[idx].strip().strip("|").split("|"))
                if len(hdrs) >= 2:
                    drows_l: list[tuple[str, ...]] = []
                    rlines_l: list[int] = []
                    cur = idx + 2
                    while cur < limit and lines[cur].count("|") >= 2:
                        if not _PIPE_SEP_RX.match(lines[cur]):
                            drows_l.append(tuple(p.strip() for p in lines[cur].strip().strip("|").split("|")))
                            rlines_l.append(cur + 1)
                        cur += 1
                    seq += 1
                    tid = f"T{seq:02d}"
                    drows = tuple(drows_l)
                    rlines = tuple(rlines_l)
                    cells = _build_grid_cells(doc_id, filename, passages, tid, hdrs, drows, rlines)
                    tables.append(GridTable(tid, doc_id, filename, "markdown", hdrs, drows, rlines, idx + 1, cells))
                    idx = cur
                    continue
            idx += 1

    discrepancies: list[dict[str, Any]] = []
    if not tables:
        return (), discrepancies

    tbl_lines: set[int] = set()
    for t in tables:
        tbl_lines.add(t.line_start)
        tbl_lines.update(t.row_lines)
    prose = [p for p in passages if not any(ln in tbl_lines for ln in range(p.line_start, p.line_end + 1))]

    for tbl in tables:
        seen_keys: dict[tuple[str, str], tuple[str, GridCell]] = {}
        for cell in tbl.cells:
            if cell.col_idx == 0 or not cell.row_key:
                continue
            lbl_norm = norm_match_text(cell.row_key)
            if len(lbl_norm) < 3:
                continue
            hit = _TABLE_NUM_RX.search(cell.text)
            if not hit:
                continue
            n_val = hit.group(1)
            u_val = (hit.group(2) or "").strip()
            if not u_val and cell.row_idx < len(tbl.rows):
                row_vals = tbl.rows[cell.row_idx]
                for ci, hname in enumerate(tbl.headers):
                    if any(tok in hname.lower() for tok in ("unit", "\u5355\u4f4d")) and ci < len(row_vals):
                        u_val = row_vals[ci].strip()
                        break
            u_low = u_val.lower()
            sig = (f"{lbl_norm}::{cell.header.lower()}", u_low)
            if sig in seen_keys and seen_keys[sig][0] != n_val:
                prev_v, prev_c = seen_keys[sig]
                discrepancies.append({
                    "kind": "intra_table_value_conflict",
                    "source_document_id": doc_id,
                    "label": cell.row_key,
                    "unit": u_val,
                    "table_value_a": prev_v,
                    "table_value_b": n_val,
                    "locator_a": cell_locator_dict(prev_c),
                    "locator_b": cell_locator_dict(cell),
                })
            else:
                seen_keys[sig] = (n_val, cell)

            if not u_val:
                continue
            for para in prose:
                if lbl_norm not in norm_match_text(para.body):
                    continue
                for phit in _TABLE_NUM_RX.finditer(para.body):
                    p_num = phit.group(1)
                    p_unit = (phit.group(2) or "").strip()
                    if p_unit.lower() == u_low and p_num != n_val:
                        discrepancies.append({
                            "kind": "text_vs_table_value_conflict",
                            "source_document_id": doc_id,
                            "label": cell.row_key,
                            "unit": u_val,
                            "table_value": f"{n_val} {u_val}".strip(),
                            "prose_value": f"{p_num} {p_unit}".strip(),
                            "table_locator": cell_locator_dict(cell),
                            "prose_paragraph_id": para.paragraph_id,
                            "prose_quote": slice_verbatim(para.body, 180),
                        })
                        break

    return tuple(tables), discrepancies[:20]


def _read_single_paper(fp: Path, root: Path | None, doc_id: str, g_offset: int, tbl_offset: int) -> tuple[SourcePaper, int, int, list[dict[str, Any]]]:
    ext = fp.suffix.lower()
    rel = fp.name
    if root is not None:
        try:
            rel = fp.relative_to(root).as_posix()
        except ValueError:
            rel = fp.name
    try:
        raw = fp.read_bytes()
    except OSError as exc:
        paper = SourcePaper(doc_id, fp.name, rel, ext.lstrip(".") or "unknown", "000000000000", "read_error", "", (), (), (f"io_err:{type(exc).__name__}",), "")
        return paper, g_offset, tbl_offset, []

    digest = short_sha(raw)
    warns: list[str] = []
    status = "ok"
    if ext == ".pdf":
        text, status, pw = _extract_pdf(fp, raw)
        warns.extend(pw)
    elif ext == ".docx":
        text, status, dw = _extract_docx(raw)
        warns.extend(dw)
    elif ext == ".xlsx":
        text, status, xw = _extract_xlsx(raw)
        warns.extend(xw)
    elif ext in {".html", ".htm", ".xml"}:
        text = _extract_markup(raw.decode("utf-8", errors="replace"))
    elif ext in {".json", ".jsonl"}:
        text = _extract_json_text(raw.decode("utf-8", errors="replace"), ext == ".jsonl")
    else:
        text = raw.decode("utf-8", errors="replace")

    if status == "ok" and not text.strip():
        status = "empty_document"
        warns.append("empty_text")

    passages, new_g = segment_text_passages(text, doc_id, fp.name, g_offset)
    if status == "ok" and not passages:
        status = "empty_document"

    tables: tuple[GridTable, ...] = ()
    t_disc: list[dict[str, Any]] = []
    if status == "ok" and passages:
        tables, t_disc = scan_paper_tables(doc_id, fp.name, text, passages, tbl_offset)

    paper = SourcePaper(
        source_document_id=doc_id,
        filename=fp.name,
        rel_path=rel,
        format_tag=ext.lstrip(".") or "text",
        digest=digest,
        parse_status=status,
        raw_text=text,
        passages=passages,
        tables=tables,
        warnings=tuple(warns),
        duplicate_of="",
    )
    return paper, new_g, tbl_offset + len(tables), t_disc


def _match_declared_file(fn_hint: str, doc_id: str, pool: list[Path], claimed: set[Path]) -> Path | None:
    base = Path(fn_hint).name.lower() if fn_hint else ""
    stem = Path(fn_hint).stem.lower() if fn_hint else ""
    did_low = doc_id.lower()
    for predicate in (
        lambda p: bool(base) and p.name.lower() == base,
        lambda p: (bool(stem) and p.stem.lower() == stem) or p.stem.lower() == did_low,
        lambda p: bool(fn_hint) and fn_hint.replace("\\", "/").lower() in p.as_posix().lower(),
    ):
        for cand in pool:
            if cand not in claimed and predicate(cand):
                return cand
    return None


def _detect_duplicates(papers: list[SourcePaper]) -> tuple[list[SourcePaper], list[dict[str, Any]]]:
    shingles: dict[str, set[str]] = {}
    for p in papers:
        if not p.is_readable:
            continue
        toks = re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]", p.raw_text.lower())
        if len(toks) >= 6:
            shingles[p.source_document_id] = {f"{toks[i]}|{toks[i+1]}|{toks[i+2]}" for i in range(len(toks) - 2)}

    dup_of: dict[str, str] = {}
    pairs: list[dict[str, Any]] = []
    ids = list(shingles.keys())
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            a, b = ids[i], ids[j]
            sa, sb = shingles[a], shingles[b]
            denom = len(sa | sb)
            if denom == 0:
                continue
            jac = len(sa & sb) / denom
            if jac >= 0.88:
                pairs.append({"doc_a": a, "doc_b": b, "jaccard": round(jac, 4), "flag": "potential_multi_version_duplicate"})
                dup_of.setdefault(b, a)

    updated = [
        p._replace(duplicate_of=dup_of[p.source_document_id]) if p.source_document_id in dup_of else p
        for p in papers
    ]
    return updated, pairs


def harvest_corpus(input_spec: Path | None, case_spec: Path | None) -> HarvestSnapshot:
    case_obj, case_path, root, warns = _locate_case(input_spec, case_spec)
    case_ok = case_path is not None and isinstance(case_obj, dict) and not any(
        w.startswith(("case_unreadable:", "nested_case_unreadable:")) for w in warns
    )
    instruction = _load_instruction(root, case_obj)
    cid = str(case_obj.get("case_id") or case_obj.get("id") or "").strip()
    if not cid and case_path is not None:
        cid = case_path.parent.name if case_path.stem.lower() in {"case", "input"} else case_path.stem
    cid = cid or "unspecified-case"

    contract_specs = parse_contract_specs(case_obj)
    workorder = _load_workorder(root, case_obj, warns)
    target_fields = _load_target_fields(root, case_obj, workorder)
    declared = _declared_doc_list(workorder)
    candidates = _collect_candidate_files(root, case_path)
    inline_docs = _inline_doc_list(case_obj)

    papers: list[SourcePaper] = []
    missing_docs: list[dict[str, str]] = []
    claimed: set[Path] = set()
    all_t_disc: list[dict[str, Any]] = []
    g_seq = 0
    t_seq = 0

    for entry in declared:
        did = entry["source_document_id"]
        hint = entry["filename"]
        matched = _match_declared_file(hint, did, candidates, claimed)
        if matched is None:
            missing_docs.append({"source_document_id": did, "filename": hint or did})
            warns.append(f"missing_declared_document:{did}")
            continue
        claimed.add(matched)
        paper, g_seq, t_seq, t_disc = _read_single_paper(matched, root, did, g_seq, t_seq)
        papers.append(paper)
        all_t_disc.extend(t_disc)

    used_ids = {p.source_document_id for p in papers}
    for fp in candidates:
        if fp in claimed:
            continue
        base_id = re.sub(r"[^A-Za-z0-9._-]+", "_", fp.stem).strip("_") or "PAPER"
        did = base_id
        n = 2
        while did in used_ids:
            did = f"{base_id}_{n}"
            n += 1
        used_ids.add(did)
        paper, g_seq, t_seq, t_disc = _read_single_paper(fp, root, did, g_seq, t_seq)
        papers.append(paper)
        all_t_disc.extend(t_disc)

    for item in inline_docs:
        did = item["source_document_id"]
        if did in used_ids:
            continue
        used_ids.add(did)
        raw_s = item["text"]
        passages, g_seq = segment_text_passages(raw_s, did, item["filename"], g_seq)
        tables, t_disc = scan_paper_tables(did, item["filename"], raw_s, passages, t_seq) if passages else ((), [])
        t_seq += len(tables)
        all_t_disc.extend(t_disc)
        papers.append(
            SourcePaper(
                source_document_id=did,
                filename=item["filename"],
                rel_path=item["filename"],
                format_tag="inline",
                digest=short_sha(raw_s.encode("utf-8")),
                parse_status="ok" if passages else "empty_document",
                raw_text=raw_s,
                passages=passages,
                tables=tables,
                warnings=(),
                duplicate_of="",
            )
        )

    papers, dup_pairs = _detect_duplicates(papers)
    case_task_only = " ".join(
        str(case_obj.get(k) or "").strip()
        for k in ("task_instruction", "instruction", "prompt")
        if isinstance(case_obj.get(k), str) and str(case_obj.get(k)).strip()
    )
    wo_has_multi = len(declared) >= 2
    multi_req = wo_has_multi or (len(declared) == 0 and bool(_MULTI_DOC_PATTERN.search(case_task_only)))

    return HarvestSnapshot(
        case_id=cid,
        case_found=case_ok,
        case_label=scrub_host_paths(str(case_path)) if case_path else "",
        input_label=scrub_host_paths(str(root)) if root else "/input",
        instruction=instruction,
        contract_specs=contract_specs,
        workorder=workorder,
        target_fields=target_fields,
        papers=tuple(papers),
        missing_docs=tuple(missing_docs),
        duplicates=tuple(dup_pairs),
        table_discrepancies=tuple(all_t_disc),
        warnings=tuple(warns),
        multi_doc_required=multi_req,
    )


def _split_long_block(prefix_hdr: str, body: str, max_bytes: int) -> list[str]:
    full = f"{prefix_hdr}{body}\n\n"
    if len(full.encode("utf-8")) <= max_bytes:
        return [full]
    out: list[str] = []
    budget = max(800, max_bytes - len(prefix_hdr.encode("utf-8")) - 48)
    lines = body.splitlines(keepends=True) or [body]
    buf = ""
    part = 1
    for ln in lines:
        if len(ln.encode("utf-8")) > budget:
            if buf:
                out.append(f"{prefix_hdr}(cont. part {part})\n{buf}\n\n")
                buf = ""
                part += 1
            step = max(300, budget // 2)
            for pos in range(0, len(ln), step):
                seg = ln[pos : pos + step]
                out.append(f"{prefix_hdr}(cont. part {part})\n{seg}\n\n")
                part += 1
        elif len((buf + ln).encode("utf-8")) > budget:
            out.append(f"{prefix_hdr}(cont. part {part})\n{buf}\n\n")
            buf = ln
            part += 1
        else:
            buf += ln
    if buf:
        out.append(f"{prefix_hdr}(cont. part {part})\n{buf}\n\n")
    return out


def write_full_chunks(snapshot: HarvestSnapshot, work_dir: Path) -> list[dict[str, Any]]:
    """Emit 100% of workorder, instructions, target-fields, and paper paragraphs into <=6KB chunks."""
    work_dir.mkdir(parents=True, exist_ok=True)
    for stale in work_dir.glob(f"{WORK_CHUNK_PREFIX}*.md"):
        try:
            stale.unlink()
        except OSError:
            pass

    atoms: list[str] = []
    if snapshot.instruction:
        atoms.extend(_split_long_block("## Task Instruction\n\n", snapshot.instruction, MAX_CHUNK_UTF8 - 120))
    if snapshot.workorder:
        wo_json = json.dumps(snapshot.workorder, ensure_ascii=False, indent=2)
        atoms.extend(_split_long_block("## Comparison Workorder JSON\n\n```json\n", f"{wo_json}\n```", MAX_CHUNK_UTF8 - 120))
    if snapshot.target_fields:
        tf_json = json.dumps(list(snapshot.target_fields), ensure_ascii=False, indent=2)
        atoms.extend(_split_long_block("## Target Fields Specification\n\n```json\n", f"{tf_json}\n```", MAX_CHUNK_UTF8 - 120))

    for paper in snapshot.papers:
        header = (
            f"## Document `{paper.source_document_id}` (`{paper.filename}`, "
            f"format=`{paper.format_tag}`, parse_status=`{paper.parse_status}`)\n\n"
        )
        atoms.append(header)
        if not paper.is_readable:
            atoms.append(f"- Unreadable document; warnings: `{list(paper.warnings)}`\n\n")
            continue
        for p in paper.passages:
            sec_tag = f" [section: {p.section}]" if p.section else ""
            p_hdr = f"### [{paper.source_document_id}:{p.paragraph_id}] (lines {p.line_start}-{p.line_end}){sec_tag}\n"
            atoms.extend(_split_long_block(p_hdr, p.body, MAX_CHUNK_UTF8 - 140))

    if not atoms:
        atoms.append("## Empty Corpus\n\nNo readable workorder or paper content was discovered.\n\n")

    chunks_meta: list[dict[str, Any]] = []
    cur_parts: list[str] = []
    cur_bytes = 0
    chunk_idx = 0

    def _flush() -> None:
        nonlocal chunk_idx, cur_bytes
        if not cur_parts:
            return
        chunk_idx += 1
        fname = f"{WORK_CHUNK_PREFIX}{chunk_idx:02d}.md"
        banner = f"# Paper Corpus Chunk {chunk_idx:02d} — {snapshot.case_id}\n\n"
        body = banner + "".join(cur_parts)
        nbytes = save_utf8(work_dir / fname, body)
        chunks_meta.append({"filename": fname, "work_path": f"/app/work/{fname}", "bytes": nbytes})
        cur_parts.clear()
        cur_bytes = 0

    banner_reserve = 96
    for atom in atoms:
        ab = len(atom.encode("utf-8"))
        if cur_parts and (cur_bytes + ab + banner_reserve) > MAX_CHUNK_UTF8:
            _flush()
        cur_parts.append(atom)
        cur_bytes += ab
    _flush()
    return chunks_meta
