"""Workorder manifest alignment, multi-format corpus reader and verbatim anchor verifier."""

from __future__ import annotations

import csv
import difflib
import hashlib
import html
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .schema_models import (
    EvidenceSpan,
    ManifestDoc,
    ParagraphRecord,
    UncertaintyNote,
    cut_raw_prefix_word_boundary,
    cut_word_boundary,
)

VISUAL_OR_TABLE_EXTS: frozenset[str] = frozenset({
    ".png", ".jpg", ".jpeg", ".svg", ".webp", ".tif", ".tiff", ".csv", ".tsv", ".xlsx", ".xls",
})

SUPPORTED_CORPUS_EXTS: frozenset[str] = frozenset({
    ".md", ".txt", ".pdf", ".csv", ".tsv", ".json", ".jsonl", ".xml",
    ".html", ".htm", ".tex", ".rst", ".yaml", ".yml", ".bib", ".ris",
    ".docx", ".xlsx",
})

SKIP_FILENAMES: frozenset[str] = frozenset({
    "case.json",
    "comparison-workorder.json",
    "comparison_workorder.json",
    "workorder.json",
    "target-fields.json",
    "task.md",
    "task.txt",
    "result.json",
    "agent_judgement.json",
    "agent_judgement.example.json",
    "agent_synthesis.json",
    "agent_synthesis.example.json",
    "agent_tasks.json",
    "anomaly-report.json",
    "comparability-audit.json",
    "comparison-matrix.json",
    "comparison-matrix.md",
    "comparison-matrix.csv",
    "conflict-analysis.json",
    "evidence-cards.json",
    "synthesis-report.md",
    "run-review.md",
    "desktop.ini",
    "thumbs.db",
    ".ds_store",
})

SUBDIR_SCAN_ORDER: tuple[str, ...] = ("", "materials", "corpus", "papers", "documents", "sources")
WORKORDER_DOC_LIST_KEYS: tuple[str, ...] = ("documents", "papers", "corpus", "sources", "input_documents")
WORKORDER_FIELD_LIST_KEYS: tuple[str, ...] = ("target_fields", "comparison_fields", "common_fields", "fields")


class _StdlibPdfDecoder:
    """Minimal dependency-free PDF text layer extractor using FlateDecode + BT/ET operators."""

    _STREAM_RX = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.S)
    _BT_RX = re.compile(rb"BT(.*?)ET", re.S)
    _TJ_STR_RX = re.compile(rb"\((?:\\.|[^\\()])*\)")
    _HEX_STR_RX = re.compile(rb"<([0-9A-Fa-f\s]{2,})>")

    @classmethod
    def decode_bytes(cls, raw: bytes) -> tuple[list[str], str]:
        chunks: list[str] = []
        for match in cls._STREAM_RX.finditer(raw):
            body = match.group(1)
            inflated = cls._try_inflate(body)
            extracted = cls._extract_text_operators(inflated)
            if extracted:
                chunks.append(extracted)
        if not chunks:
            direct = cls._extract_text_operators(raw)
            if direct:
                chunks.append(direct)
        cleaned = [c for c in (cls._clean_chunk(item) for item in chunks) if len(c) >= 4]
        return cleaned, "stdlib_pdf"

    @staticmethod
    def _try_inflate(stream_bytes: bytes) -> bytes:
        for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
            try:
                return zlib.decompress(stream_bytes, wbits)
            except zlib.error:
                continue
        return stream_bytes

    @classmethod
    def _extract_text_operators(cls, content: bytes) -> str:
        pieces: list[str] = []
        for block_match in cls._BT_RX.finditer(content):
            block = block_match.group(1)
            for s_match in cls._TJ_STR_RX.finditer(block):
                decoded = cls._unescape_pdf_literal(s_match.group(0)[1:-1])
                if decoded.strip():
                    pieces.append(decoded)
            for h_match in cls._HEX_STR_RX.finditer(block):
                decoded = cls._decode_hex_string(h_match.group(1))
                if decoded.strip():
                    pieces.append(decoded)
        return " ".join(pieces)

    @staticmethod
    def _unescape_pdf_literal(raw: bytes) -> str:
        out = bytearray()
        i = 0
        limit = len(raw)
        while i < limit:
            ch = raw[i]
            if ch == 92 and i + 1 < limit:
                nxt = raw[i + 1]
                match nxt:
                    case 110:
                        out.append(10)
                    case 114:
                        out.append(13)
                    case 116:
                        out.append(9)
                    case 40 | 41 | 92:
                        out.append(nxt)
                    case _:
                        out.append(nxt)
                i += 2
            else:
                out.append(ch)
                i += 1
        return out.decode("latin-1", errors="ignore")

    @staticmethod
    def _decode_hex_string(hex_bytes: bytes) -> str:
        compact = re.sub(rb"\s+", b"", hex_bytes)
        if len(compact) % 2 == 1:
            compact += b"0"
        try:
            decoded = bytes.fromhex(compact.decode("ascii"))
        except ValueError:
            return ""
        if decoded.startswith(b"\xfe\xff"):
            return decoded[2:].decode("utf-16-be", errors="ignore")
        if b"\x00" in decoded and len(decoded) % 2 == 0:
            return decoded.decode("utf-16-be", errors="ignore")
        return decoded.decode("latin-1", errors="ignore")

    @staticmethod
    def _clean_chunk(text: str) -> str:
        printable = "".join(ch if (ch.isprintable() or ch in "\n\t") else " " for ch in text)
        return re.sub(r"\s+", " ", printable).strip()


class MultiFormatReader:
    """Reads scientific corpus documents across text, markup, tabular, XML, BibTeX/RIS, PDF and Office formats."""

    def read_document(self, path: Path) -> tuple[list[tuple[str, str]], str, str]:
        """Return ([(locator_label, text_block), ...], backend_name, issue_note)."""
        ext = path.suffix.lower()
        try:
            match ext:
                case ".pdf":
                    return self._read_pdf(path)
                case ".docx":
                    return self._read_docx(path)
                case ".xlsx":
                    return self._read_xlsx(path)
                case ".csv" | ".tsv":
                    return self._read_delimited(path, delimiter="\t" if ext == ".tsv" else ",")
                case ".json":
                    return self._read_json_doc(path)
                case ".jsonl":
                    return self._read_jsonl_doc(path)
                case ".xml":
                    return self._read_xml(path)
                case ".html" | ".htm":
                    return self._read_html(path)
                case ".tex":
                    return self._read_tex(path)
                case ".bib" | ".ris":
                    return self._read_bib_or_ris(path)
                case _:
                    return self._read_plain_markdown(path)
        except Exception as exc:
            return [], "error", f"read_error:{type(exc).__name__}:{exc}"

    def _read_plain_markdown(self, path: Path) -> tuple[list[tuple[str, str]], str, str]:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        return self._split_markdown_blocks(text), "utf8_text", ""

    def _read_html(self, path: Path) -> tuple[list[tuple[str, str]], str, str]:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
        no_script = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw)
        as_lines = re.sub(r"(?i)</?(?:p|div|br|li|tr|h[1-6]|section|article)[^>]*>", "\n\n", no_script)
        stripped = html.unescape(re.sub(r"<[^>]+>", " ", as_lines))
        return self._split_markdown_blocks(stripped), "html_stdlib", ""

    def _read_xml(self, path: Path) -> tuple[list[tuple[str, str]], str, str]:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
        blocks: list[tuple[str, str]] = []
        try:
            root = ET.fromstring(raw)
            for idx, elem in enumerate(root.iter(), start=1):
                txt = re.sub(r"\s+", " ", (elem.text or "")).strip()
                if len(txt) >= 12:
                    tag = elem.tag.split("}")[-1]
                    blocks.append((f"xml:{tag}[{idx}]", txt))
                    if len(blocks) >= 120:
                        break
            if blocks:
                return blocks, "xml_stdlib", ""
        except ET.ParseError:
            pass
        fallback = re.sub(r"<[^>]+>", " ", raw)
        return self._split_markdown_blocks(html.unescape(fallback)), "xml_fallback", ""

    def _read_tex(self, path: Path) -> tuple[list[tuple[str, str]], str, str]:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
        no_comments = re.sub(r"(?m)(?<!\\)%.*$", "", raw)
        cleaned = re.sub(r"\\(?:section|subsection|subsubsection)\*?\{([^}]+)\}", r"\n\n# \1\n\n", no_comments)
        return self._split_markdown_blocks(cleaned), "tex_stdlib", ""

    def _read_bib_or_ris(self, path: Path) -> tuple[list[tuple[str, str]], str, str]:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
        ext = path.suffix.lower()
        blocks: list[tuple[str, str]] = []
        if ext == ".bib":
            entries = re.split(r"(?m)^(?=@[A-Za-z]+\s*\{)", raw)
            for idx, chunk in enumerate(entries[:80], start=1):
                cleaned = re.sub(r"\s+", " ", chunk).strip()
                if len(cleaned) >= 12:
                    blocks.append((f"bib:{idx}", cleaned))
        else:
            records = re.split(r"(?m)^ER\s*-\s*$", raw)
            for idx, rec in enumerate(records[:80], start=1):
                cleaned = "; ".join(ln.strip() for ln in rec.splitlines() if ln.strip())
                if len(cleaned) >= 12:
                    blocks.append((f"ris:{idx}", cleaned))
        return blocks, f"{ext.lstrip('.')}_stdlib", "" if blocks else "empty_bibliography"

    def _read_delimited(self, path: Path, delimiter: str) -> tuple[list[tuple[str, str]], str, str]:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
        reader = csv.reader(io.StringIO(raw), delimiter=delimiter)
        rows = [row for row in reader if any(cell.strip() for cell in row)]
        if not rows:
            return [], "csv_stdlib", "empty_table"
        header = rows[0]
        blocks: list[tuple[str, str]] = [("row:header", " | ".join(header))]
        for idx, row in enumerate(rows[1:121], start=1):
            paired = "; ".join(
                f"{header[c] if c < len(header) else f'col{c+1}'}={val.strip()}"
                for c, val in enumerate(row)
                if val.strip()
            )
            if paired:
                blocks.append((f"row:{idx}", paired))
        return blocks, "csv_stdlib", ""

    def _read_json_doc(self, path: Path) -> tuple[list[tuple[str, str]], str, str]:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
        payload = json.loads(raw)
        blocks: list[tuple[str, str]] = []
        match payload:
            case dict() as mapping:
                for key, val in mapping.items():
                    if isinstance(val, (str, int, float)):
                        blocks.append((f"field:{key}", f"{key}: {val}"))
                    elif isinstance(val, list):
                        for i, item in enumerate(val[:60], start=1):
                            if isinstance(item, dict) and any(k in item for k in ("text", "content", "body")):
                                rendered = str(item.get("text") or item.get("content") or item.get("body"))
                            else:
                                rendered = json.dumps(item, ensure_ascii=False) if isinstance(item, (dict, list)) else str(item)
                            if rendered.strip():
                                blocks.append((f"field:{key}[{i}]", rendered.strip()))
                    elif isinstance(val, dict):
                        blocks.append((f"field:{key}", json.dumps(val, ensure_ascii=False)))
            case list() as seq:
                for i, item in enumerate(seq[:80], start=1):
                    blocks.append((f"item:{i}", json.dumps(item, ensure_ascii=False) if isinstance(item, (dict, list)) else str(item)))
            case _:
                blocks.append(("root", str(payload)))
        return blocks, "json_stdlib", ""

    def _read_jsonl_doc(self, path: Path) -> tuple[list[tuple[str, str]], str, str]:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
        blocks: list[tuple[str, str]] = []
        for idx, line in enumerate(raw.splitlines()[:120], start=1):
            st = line.strip()
            if not st:
                continue
            try:
                obj = json.loads(st)
                if isinstance(obj, dict) and any(k in obj for k in ("text", "content", "body")):
                    st = str(obj.get("text") or obj.get("content") or obj.get("body")).strip()
            except ValueError:
                pass
            if st:
                blocks.append((f"line:{idx}", st))
        return blocks, "jsonl_stdlib", "" if blocks else "empty_jsonl"

    def _read_pdf(self, path: Path) -> tuple[list[tuple[str, str]], str, str]:
        # Tier 1: PyMuPDF (fitz) — strictly guarded & stderr-silenced
        try:
            import fitz  # type: ignore

            try:
                fitz.TOOLS.mupdf_display_errors(False)
            except Exception:
                pass
            blocks: list[tuple[str, str]] = []
            with fitz.open(str(path)) as doc:
                if doc.is_encrypted and not doc.authenticate(""):
                    return [], "pymupdf", "encrypted_pdf"
                for page_no, page in enumerate(doc, start=1):
                    txt = page.get_text("text") or ""
                    for seg in self._split_plain_paragraphs(txt):
                        blocks.append((f"p.{page_no}", seg))
            if blocks:
                return blocks, "pymupdf", ""
            return [], "pymupdf", "scanned_no_text_layer"
        except ImportError:
            pass
        except Exception:
            pass

        # Tier 2: pypdf — strictly guarded
        try:
            import pypdf  # type: ignore

            blocks = []
            reader = pypdf.PdfReader(str(path))
            if reader.is_encrypted:
                return [], "pypdf", "encrypted_pdf"
            for page_no, page in enumerate(reader.pages, start=1):
                txt = page.extract_text() or ""
                for seg in self._split_plain_paragraphs(txt):
                    blocks.append((f"p.{page_no}", seg))
            if blocks:
                return blocks, "pypdf", ""
            return [], "pypdf", "scanned_no_text_layer"
        except ImportError:
            pass
        except Exception:
            pass

        # Tier 3: pdfplumber — strictly guarded
        try:
            import pdfplumber  # type: ignore

            blocks = []
            with pdfplumber.open(str(path)) as pdf:
                for page_no, page in enumerate(pdf.pages, start=1):
                    txt = page.extract_text() or ""
                    for seg in self._split_plain_paragraphs(txt):
                        blocks.append((f"p.{page_no}", seg))
            if blocks:
                return blocks, "pdfplumber", ""
            return [], "pdfplumber", "scanned_no_text_layer"
        except ImportError:
            pass
        except Exception:
            pass

        # Tier 4: pure-stdlib PDF stream decoder
        raw = path.read_bytes()
        chunks, backend = _StdlibPdfDecoder.decode_bytes(raw)
        if not chunks:
            return [], backend, "scanned_no_text_layer"
        return [(f"p.{idx}", chunk) for idx, chunk in enumerate(chunks, start=1)], backend, ""

    def _read_docx(self, path: Path) -> tuple[list[tuple[str, str]], str, str]:
        try:
            import docx  # type: ignore

            document = docx.Document(str(path))
            blocks = [
                (f"para:{idx}", p.text.strip())
                for idx, p in enumerate(document.paragraphs, start=1)
                if p.text and p.text.strip()
            ]
            return blocks, "python_docx", "" if blocks else "empty_document"
        except ImportError:
            return self._read_docx_stdlib(path)
        except Exception:
            return self._read_docx_stdlib(path)

    @staticmethod
    def _read_docx_stdlib(path: Path) -> tuple[list[tuple[str, str]], str, str]:
        try:
            with zipfile.ZipFile(path, "r") as zf:
                if "word/document.xml" not in zf.namelist():
                    return [], "docx_stdlib", "missing_word_document_xml"
                xml_bytes = zf.read("word/document.xml")
            root = ET.fromstring(xml_bytes)
            blocks: list[tuple[str, str]] = []
            p_idx = 0
            for elem in root.iter():
                if elem.tag.endswith("}p"):
                    texts = [node.text for node in elem.iter() if node.tag.endswith("}t") and node.text]
                    joined = "".join(texts).strip()
                    if joined:
                        p_idx += 1
                        blocks.append((f"para:{p_idx}", joined))
            return blocks, "docx_stdlib", "" if blocks else "empty_document"
        except Exception as exc:
            return [], "docx_stdlib", f"docx_parse_error:{type(exc).__name__}"

    def _read_xlsx(self, path: Path) -> tuple[list[tuple[str, str]], str, str]:
        try:
            import openpyxl  # type: ignore

            wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
            blocks: list[tuple[str, str]] = []
            for sheet_name in wb.sheetnames[:6]:
                ws = wb[sheet_name]
                for r_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
                    if r_idx > 60:
                        break
                    cells = [str(v).strip() for v in row if v is not None and str(v).strip()]
                    if cells:
                        blocks.append((f"{sheet_name}:r{r_idx}", " | ".join(cells)))
            return blocks, "openpyxl", "" if blocks else "empty_workbook"
        except ImportError:
            return self._read_xlsx_stdlib(path)
        except Exception:
            return self._read_xlsx_stdlib(path)

    @staticmethod
    def _read_xlsx_stdlib(path: Path) -> tuple[list[tuple[str, str]], str, str]:
        try:
            with zipfile.ZipFile(path, "r") as zf:
                shared: list[str] = []
                if "xl/sharedStrings.xml" in zf.namelist():
                    sroot = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                    for si in sroot.iter():
                        if si.tag.endswith("}si"):
                            shared.append("".join(t.text for t in si.iter() if t.tag.endswith("}t") and t.text))
                sheets = sorted(n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
                blocks: list[tuple[str, str]] = []
                for s_idx, sname in enumerate(sheets[:4], start=1):
                    root = ET.fromstring(zf.read(sname))
                    r_no = 0
                    for row in root.iter():
                        if not row.tag.endswith("}row"):
                            continue
                        vals: list[str] = []
                        for cell in row:
                            if not cell.tag.endswith("}c"):
                                continue
                            ctype = cell.attrib.get("t", "")
                            v_el = next((ch for ch in cell if ch.tag.endswith("}v")), None)
                            if v_el is None or v_el.text is None:
                                continue
                            raw_v = v_el.text.strip()
                            if ctype == "s" and raw_v.isdigit() and int(raw_v) < len(shared):
                                vals.append(shared[int(raw_v)].strip())
                            elif raw_v:
                                vals.append(raw_v)
                        if vals:
                            r_no += 1
                            blocks.append((f"sheet{s_idx}:r{r_no}", " | ".join(vals)))
                        if r_no >= 60:
                            break
                return blocks, "xlsx_stdlib", "" if blocks else "empty_workbook"
        except Exception as exc:
            return [], "xlsx_stdlib", f"xlsx_parse_error:{type(exc).__name__}"

    def _split_markdown_blocks(self, text: str) -> list[tuple[str, str]]:
        blocks: list[tuple[str, str]] = []
        current_sec = "intro"
        for raw_block in re.split(r"\r?\n\s*\r?\n", text):
            cleaned = raw_block.strip()
            if not cleaned:
                continue
            if cleaned.startswith("#"):
                heading = cleaned.lstrip("#").strip()
                current_sec = cut_word_boundary(heading, 48) if heading else current_sec
                blocks.append((f"sec:{current_sec}", cleaned))
            else:
                blocks.append((f"sec:{current_sec}", cleaned))
        return blocks

    @staticmethod
    def _split_plain_paragraphs(text: str) -> list[str]:
        parts = [p.strip() for p in re.split(r"\r?\n\s*\r?\n", text) if p.strip()]
        if len(parts) == 1 and len(parts[0]) > 900:
            lines = [ln.strip() for ln in parts[0].splitlines() if ln.strip()]
            grouped: list[str] = []
            buf: list[str] = []
            for ln in lines:
                buf.append(ln)
                if sum(len(x) for x in buf) >= 420:
                    grouped.append(" ".join(buf))
                    buf = []
            if buf:
                grouped.append(" ".join(buf))
            return grouped
        return parts


@dataclass(slots=True)
class LoadedCorpus:
    input_dir: Path | None
    case_path: Path | None
    case_data: dict[str, Any]
    workorder_path: Path | None
    workorder_data: dict[str, Any]
    task_text: str
    manifest: list[ManifestDoc] = field(default_factory=list)
    paragraphs: list[ParagraphRecord] = field(default_factory=list)
    paragraphs_by_doc: dict[str, list[ParagraphRecord]] = field(default_factory=dict)
    raw_text_by_doc: dict[str, str] = field(default_factory=dict)
    uncertainties: list[UncertaintyNote] = field(default_factory=list)
    attached_aux_files: list[str] = field(default_factory=list)
    target_fields_path: Path | None = None
    target_fields_specs: list[dict[str, Any]] = field(default_factory=list)
    case_missing: bool = False
    case_empty: bool = False


class CorpusDiscovery:
    """Discovers case descriptor, workorder manifest, optional target-fields.json and real corpus files."""

    def __init__(self) -> None:
        self._reader = MultiFormatReader()

    def load(self, case_arg: Path | None = None, input_arg: Path | None = None) -> LoadedCorpus:
        input_dir, case_path = self._resolve_input_and_case(case_arg, input_arg)
        if input_dir is None or not input_dir.is_dir():
            return LoadedCorpus(
                input_dir=input_dir,
                case_path=case_path,
                case_data={},
                workorder_path=None,
                workorder_data={},
                task_text="",
                uncertainties=[
                    UncertaintyNote(
                        kind="input_missing",
                        item="input_directory",
                        detail=f"Input directory or case path not found: {case_arg or input_arg}",
                        resolution="Returned honest input_error envelope without fabricated evidence",
                    )
                ],
                case_missing=True,
            )

        case_data, case_missing, case_empty, case_note = self._load_json_safe(case_path)
        uncertainties: list[UncertaintyNote] = []
        if case_note:
            uncertainties.append(case_note)

        workorder_path = self._find_workorder(input_dir)
        workorder_data, _, _, wo_note = self._load_json_safe(workorder_path) if workorder_path else ({}, False, False, None)
        if wo_note:
            uncertainties.append(wo_note)

        target_fields_path = self._find_target_fields(input_dir)
        target_specs = self._load_target_fields_specs(target_fields_path, workorder_data)

        task_text = self._read_task_text(input_dir)

        manifest, paragraphs, by_doc, raw_by_doc, load_notes = self._ingest_documents(input_dir, workorder_data)
        uncertainties.extend(load_notes)

        dup_notes = self._detect_duplicate_versions(manifest, raw_by_doc)
        uncertainties.extend(dup_notes)

        attached_aux = self._discover_visual_or_table_files(input_dir)

        return LoadedCorpus(
            input_dir=input_dir,
            case_path=case_path,
            case_data=case_data,
            workorder_path=workorder_path,
            workorder_data=workorder_data,
            task_text=task_text,
            manifest=manifest,
            paragraphs=paragraphs,
            paragraphs_by_doc=by_doc,
            raw_text_by_doc=raw_by_doc,
            uncertainties=uncertainties,
            attached_aux_files=attached_aux,
            target_fields_path=target_fields_path,
            target_fields_specs=target_specs,
            case_missing=case_missing,
            case_empty=case_empty,
        )

    @staticmethod
    def _read_task_text(input_dir: Path) -> str:
        for name in ("task.md", "task.txt"):
            cand = input_dir / name
            if cand.is_file():
                return cand.read_text(encoding="utf-8-sig", errors="replace")
        for entry in sorted(input_dir.rglob("*")):
            if entry.is_file() and entry.name.lower() in ("task.md", "task.txt"):
                return entry.read_text(encoding="utf-8-sig", errors="replace")
        return ""

    @staticmethod
    def _discover_visual_or_table_files(input_dir: Path) -> list[str]:
        found: list[str] = []
        seen: set[str] = set()
        for entry in sorted(input_dir.rglob("*")):
            if not entry.is_file():
                continue
            if any(part.startswith(".") or part == "__pycache__" for part in entry.relative_to(input_dir).parts):
                continue
            if entry.suffix.lower() in VISUAL_OR_TABLE_EXTS:
                rel = entry.relative_to(input_dir).as_posix()
                if rel not in seen:
                    seen.add(rel)
                    found.append(rel)
        return found

    @staticmethod
    def _resolve_input_and_case(case_arg: Path | None, input_arg: Path | None) -> tuple[Path | None, Path | None]:
        if case_arg is not None:
            if case_arg.is_dir():
                return case_arg, case_arg / "case.json"
            if case_arg.is_file():
                return case_arg.parent, case_arg
            return (case_arg.parent if case_arg.parent.is_dir() else None), case_arg
        if input_arg is not None:
            if input_arg.is_file():
                return input_arg.parent, input_arg
            direct = input_arg / "case.json"
            if direct.is_file() or not input_arg.is_dir():
                return input_arg, direct
            nested = next((p for p in sorted(input_arg.rglob("case.json")) if p.is_file()), None)
            return input_arg, nested or direct
        default_in = Path("/input")
        return default_in, default_in / "case.json"

    @staticmethod
    def _load_json_safe(path: Path | None) -> tuple[dict[str, Any], bool, bool, UncertaintyNote | None]:
        if path is None or not path.is_file():
            return (
                {},
                True,
                False,
                UncertaintyNote(
                    kind="input_missing",
                    item=path.name if path else "case.json",
                    detail=f"Required JSON file does not exist: {path}",
                    resolution="Proceeded with safe empty descriptor and flagged status accordingly",
                ),
            )
        try:
            raw = path.read_text(encoding="utf-8-sig", errors="replace").strip()
            if not raw:
                return (
                    {},
                    False,
                    True,
                    UncertaintyNote(
                        kind="empty_input",
                        item=path.name,
                        detail=f"{path.name} is empty",
                        resolution="Flagged insufficient input without synthesizing fields",
                    ),
                )
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                return (
                    {},
                    False,
                    True,
                    UncertaintyNote(
                        kind="malformed_input",
                        item=path.name,
                        detail=f"{path.name} root must be a JSON object",
                        resolution="Treated as invalid case descriptor",
                    ),
                )
            if not parsed:
                return (
                    {},
                    False,
                    True,
                    UncertaintyNote(
                        kind="empty_input",
                        item=path.name,
                        detail=f"{path.name} contains an empty JSON object {{}}",
                        resolution="Flagged empty case contract without fabricating results",
                    ),
                )
            return parsed, False, False, None
        except Exception as exc:
            return (
                {},
                True,
                False,
                UncertaintyNote(
                    kind="malformed_input",
                    item=path.name,
                    detail=f"JSON parse failed ({type(exc).__name__}: {exc})",
                    resolution="Aborted normal parsing and emitted input_error",
                ),
            )

    @staticmethod
    def _find_workorder(input_dir: Path) -> Path | None:
        for name in ("comparison-workorder.json", "comparison_workorder.json", "workorder.json"):
            cand = input_dir / name
            if cand.is_file():
                return cand
        for item in sorted(input_dir.rglob("*.json")):
            low = item.name.lower()
            if item.is_file() and "workorder" in low and low != "case.json":
                return item
        return None

    @staticmethod
    def _find_target_fields(input_dir: Path) -> Path | None:
        direct = input_dir / "target-fields.json"
        if direct.is_file():
            return direct
        for item in sorted(input_dir.rglob("*.json")):
            if item.is_file() and item.name.lower() in ("target-fields.json", "target_fields.json"):
                return item
        return None

    @staticmethod
    def _load_target_fields_specs(tf_path: Path | None, workorder: dict[str, Any]) -> list[dict[str, Any]]:
        specs: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        def _append_raw(raw_list: Any) -> None:
            if not isinstance(raw_list, list):
                return
            for item in raw_list:
                if isinstance(item, str) and item.strip():
                    fid = item.strip()
                    if fid.lower() not in seen_ids:
                        seen_ids.add(fid.lower())
                        specs.append({"field_id": fid, "description": fid})
                elif isinstance(item, dict):
                    fid = str(item.get("field_id") or item.get("id") or item.get("name") or "").strip()
                    if fid and fid.lower() not in seen_ids:
                        seen_ids.add(fid.lower())
                        specs.append(dict(item))

        if tf_path is not None and tf_path.is_file():
            try:
                parsed = json.loads(tf_path.read_text(encoding="utf-8-sig", errors="replace"))
                if isinstance(parsed, list):
                    _append_raw(parsed)
                elif isinstance(parsed, dict):
                    for key in WORKORDER_FIELD_LIST_KEYS:
                        _append_raw(parsed.get(key))
            except Exception:
                pass

        if isinstance(workorder, dict):
            for key in WORKORDER_FIELD_LIST_KEYS:
                _append_raw(workorder.get(key))

        return specs

    def _discover_disk_files(self, input_dir: Path) -> list[Path]:
        discovered: list[Path] = []
        seen: set[Path] = set()

        def _accept(entry: Path) -> None:
            if not entry.is_file():
                return
            rel_parts = entry.relative_to(input_dir).parts
            if any(p.startswith(".") or p == "__pycache__" for p in rel_parts):
                return
            low = entry.name.lower()
            if low in SKIP_FILENAMES or "workorder" in low or low.startswith("agent_"):
                return
            if entry.suffix.lower() not in SUPPORTED_CORPUS_EXTS:
                return
            resolved = entry.resolve()
            if resolved not in seen:
                seen.add(resolved)
                discovered.append(entry)

        # Priority scan order first, then recursive sweep for arbitrary nested subtrees
        for sub in SUBDIR_SCAN_ORDER:
            folder = input_dir / sub if sub else input_dir
            if folder.is_dir():
                for entry in sorted(folder.iterdir()):
                    _accept(entry)
        for entry in sorted(input_dir.rglob("*")):
            _accept(entry)
        return discovered

    def _ingest_documents(
        self,
        input_dir: Path,
        workorder: dict[str, Any],
    ) -> tuple[
        list[ManifestDoc],
        list[ParagraphRecord],
        dict[str, list[ParagraphRecord]],
        dict[str, str],
        list[UncertaintyNote],
    ]:
        disk_files = self._discover_disk_files(input_dir)
        disk_by_rel: dict[str, Path] = {
            p.relative_to(input_dir).as_posix().lower(): p for p in disk_files
        }
        disk_by_name: dict[str, Path] = {p.name.lower(): p for p in disk_files}
        disk_by_stem: dict[str, Path] = {p.stem.lower(): p for p in disk_files}

        ordered_plan: list[tuple[str, str, Path | None, bool]] = []
        claimed_paths: set[Path] = set()
        used_ids: set[str] = set()

        wo_docs: list[Any] = []
        if isinstance(workorder, dict):
            for key in WORKORDER_DOC_LIST_KEYS:
                candidate = workorder.get(key)
                if isinstance(candidate, list) and candidate:
                    wo_docs = candidate
                    break

        for entry in wo_docs:
            if not isinstance(entry, dict):
                continue
            official_id = str(
                entry.get("source_document_id")
                or entry.get("document_id")
                or entry.get("doc_id")
                or entry.get("id")
                or ""
            ).strip()
            fname = str(
                entry.get("filename")
                or entry.get("file")
                or entry.get("path")
                or entry.get("source_file")
                or entry.get("name")
                or ""
            ).strip()
            matched_path = self._match_declared_file(input_dir, fname, disk_by_rel, disk_by_name, disk_by_stem)
            if matched_path is not None:
                claimed_paths.add(matched_path.resolve())
            if not official_id:
                official_id = Path(fname).stem if fname else f"DOC-{len(ordered_plan) + 1:02d}"
            used_ids.add(official_id)
            ordered_plan.append((official_id, fname or (matched_path.name if matched_path else official_id), matched_path, True))

        for path in disk_files:
            if path.resolve() in claimed_paths:
                continue
            cand_id = path.stem
            if cand_id in used_ids:
                cand_id = f"{cand_id}_{len(used_ids) + 1}"
            used_ids.add(cand_id)
            ordered_plan.append((cand_id, path.name, path, False))

        manifest: list[ManifestDoc] = []
        all_paragraphs: list[ParagraphRecord] = []
        by_doc: dict[str, list[ParagraphRecord]] = {}
        raw_by_doc: dict[str, str] = {}
        notes: list[UncertaintyNote] = []
        pid_counter = 0

        for doc_id, fname, fpath, in_wo in ordered_plan:
            if fpath is None or not fpath.is_file():
                manifest.append(
                    ManifestDoc(
                        source_document_id=doc_id,
                        filename=fname,
                        rel_path=fname,
                        declared_in_workorder=in_wo,
                        readable=False,
                        extraction_backend="missing",
                        issue="declared_in_workorder_but_missing_on_disk",
                    )
                )
                notes.append(
                    UncertaintyNote(
                        kind="missing_document",
                        item=doc_id,
                        detail=f"Workorder document '{fname}' ({doc_id}) was not found under input directory",
                        resolution="Retained missing entry in manifest without fabricating values",
                        documents=[doc_id],
                    )
                )
                continue

            blocks, backend, issue = self._reader.read_document(fpath)
            rel_str = fpath.relative_to(input_dir).as_posix()
            doc_paras: list[ParagraphRecord] = []
            for loc_tag, block_text in blocks:
                pid_counter += 1
                pid = f"P{pid_counter:03d}"
                sec_hint = loc_tag.split(":", 1)[1] if ":" in loc_tag else loc_tag
                rec = ParagraphRecord(
                    paragraph_id=pid,
                    source_document_id=doc_id,
                    filename=fpath.name,
                    locator=f"{loc_tag} / {pid}",
                    raw_text=block_text,
                    section_hint=sec_hint,
                )
                doc_paras.append(rec)
                all_paragraphs.append(rec)

            joined = "\n\n".join(p.raw_text for p in doc_paras)
            title = self._infer_doc_title(doc_paras, fpath.name)
            digest = hashlib.sha256(joined.encode("utf-8", errors="ignore")).hexdigest()[:12] if joined else ""
            readable = bool(joined.strip())
            if not readable and not issue:
                issue = "empty_document_content"
            if issue:
                notes.append(
                    UncertaintyNote(
                        kind="document_extraction_issue",
                        item=doc_id,
                        detail=f"Document '{fpath.name}' ({doc_id}) issue: {issue}",
                        resolution="Kept document in manifest with honest readability flag; no inferred text added",
                        documents=[doc_id],
                    )
                )

            manifest.append(
                ManifestDoc(
                    source_document_id=doc_id,
                    filename=fpath.name,
                    rel_path=rel_str,
                    declared_in_workorder=in_wo,
                    readable=readable,
                    char_count=len(joined),
                    paragraph_count=len(doc_paras),
                    extraction_backend=backend,
                    issue=issue,
                    title=title,
                    content_sha12=digest,
                )
            )
            by_doc[doc_id] = doc_paras
            raw_by_doc[doc_id] = joined

        return manifest, all_paragraphs, by_doc, raw_by_doc, notes

    @staticmethod
    def _match_declared_file(
        input_dir: Path,
        fname: str,
        by_rel: dict[str, Path],
        by_name: dict[str, Path],
        by_stem: dict[str, Path],
    ) -> Path | None:
        if not fname:
            return None
        direct = input_dir / fname
        if direct.is_file():
            return direct
        norm = fname.replace("\\", "/").lstrip("./").lower()
        base = Path(norm).name
        stem = Path(norm).stem
        return by_rel.get(norm) or by_name.get(base) or by_stem.get(stem)

    @staticmethod
    def _infer_doc_title(paras: list[ParagraphRecord], fallback_name: str) -> str:
        for para in paras[:3]:
            first_line = para.raw_text.splitlines()[0].strip()
            if first_line.startswith("#"):
                cleaned = first_line.lstrip("#").strip()
                if cleaned:
                    return cut_word_boundary(cleaned, 140)
        if paras:
            lead = re.sub(r"\s+", " ", paras[0].raw_text).strip()
            return cut_word_boundary(lead, 110)
        return fallback_name

    @staticmethod
    def _detect_duplicate_versions(
        manifest: list[ManifestDoc],
        raw_by_doc: dict[str, str],
    ) -> list[UncertaintyNote]:
        notes: list[UncertaintyNote] = []
        readable_docs = [m for m in manifest if m.readable]
        for idx, doc_a in enumerate(readable_docs):
            tok_a = set(re.findall(r"[a-z0-9]{4,}|[\u4e00-\u9fff]{2,}", raw_by_doc.get(doc_a.source_document_id, "").lower()))
            if len(tok_a) < 12:
                continue
            for doc_b in readable_docs[idx + 1 :]:
                tok_b = set(re.findall(r"[a-z0-9]{4,}|[\u4e00-\u9fff]{2,}", raw_by_doc.get(doc_b.source_document_id, "").lower()))
                if len(tok_b) < 12:
                    continue
                overlap = len(tok_a & tok_b) / max(len(tok_a | tok_b), 1)
                if overlap >= 0.88:
                    notes.append(
                        UncertaintyNote(
                            kind="potential_multi_version_duplicate",
                            item=f"{doc_a.source_document_id} vs {doc_b.source_document_id}",
                            detail=f"High lexical overlap ({overlap:.2f}) indicates possible duplicate or revised version of the same paper",
                            resolution="Retained both entries separately and flagged before pooling",
                            documents=[doc_a.source_document_id, doc_b.source_document_id],
                        )
                    )
        return notes


class VerbatimAnchorIndex:
    """Strict >=0.85 verbatim quote anchor verifier mapping quotes back to exact raw slices."""

    def __init__(self, paragraphs: list[ParagraphRecord]) -> None:
        self._paragraphs = list(paragraphs)
        self._by_pid: dict[str, ParagraphRecord] = {p.paragraph_id: p for p in self._paragraphs}
        self._by_doc: dict[str, list[ParagraphRecord]] = {}
        for para in self._paragraphs:
            self._by_doc.setdefault(para.source_document_id, []).append(para)

    @staticmethod
    def _normalize_with_map(raw: str) -> tuple[str, list[int]]:
        chars: list[str] = []
        idx_map: list[int] = []
        in_space = True
        for pos, ch in enumerate(raw):
            if ch.isspace():
                if not in_space:
                    chars.append(" ")
                    idx_map.append(pos)
                in_space = True
            else:
                chars.append(ch)
                idx_map.append(pos)
                in_space = False
        while chars and chars[-1] == " ":
            chars.pop()
            idx_map.pop()
        return "".join(chars), idx_map

    @classmethod
    def _find_exact_or_ws_slice(cls, raw: str, query: str) -> tuple[str | None, float]:
        q = query.strip()
        if not q:
            return None, 0.0
        if q in raw:
            return q, 1.0
        norm_raw, idx_map = cls._normalize_with_map(raw)
        norm_q = re.sub(r"\s+", " ", q).strip()
        if not norm_q or not idx_map:
            return None, 0.0
        pos = norm_raw.find(norm_q)
        if pos >= 0:
            end_pos = pos + len(norm_q) - 1
            if end_pos < len(idx_map):
                return raw[idx_map[pos] : idx_map[end_pos] + 1], 0.98
        low_pos = norm_raw.lower().find(norm_q.lower())
        if low_pos >= 0:
            end_pos = low_pos + len(norm_q) - 1
            if end_pos < len(idx_map):
                return raw[idx_map[low_pos] : idx_map[end_pos] + 1], 0.95
        return None, 0.0

    @staticmethod
    def _split_sentences(raw: str) -> list[str]:
        parts: list[str] = []
        cursor = 0
        for match in re.finditer(r"(?<=[.!?。！？])\s+|\r?\n+", raw):
            seg = raw[cursor : match.start()].strip()
            if seg:
                parts.append(seg)
            cursor = match.end()
        tail = raw[cursor:].strip()
        if tail:
            parts.append(tail)
        return parts or ([raw.strip()] if raw.strip() else [])

    def _ordered_candidates(self, doc_hint: str, pid_hint: str) -> list[ParagraphRecord]:
        ordered: list[ParagraphRecord] = []
        seen: set[str] = set()
        if pid_hint and pid_hint in self._by_pid:
            p = self._by_pid[pid_hint]
            ordered.append(p)
            seen.add(p.paragraph_id)
        if doc_hint and doc_hint in self._by_doc:
            for p in self._by_doc[doc_hint]:
                if p.paragraph_id not in seen:
                    ordered.append(p)
                    seen.add(p.paragraph_id)
        for p in self._paragraphs:
            if p.paragraph_id not in seen:
                ordered.append(p)
                seen.add(p.paragraph_id)
        return ordered

    def verify_and_snap(
        self,
        quote: str,
        doc_hint: str = "",
        pid_hint: str = "",
        min_score: float = 0.85,
    ) -> EvidenceSpan:
        cleaned = str(quote or "").strip()
        candidates = self._ordered_candidates(doc_hint, pid_hint)
        if not cleaned or not candidates:
            return EvidenceSpan(
                source_document_id=doc_hint,
                paragraph_id=pid_hint,
                locator=pid_hint,
                verbatim_quote=cleaned,
                match_score=0.0,
                verified=False,
            )

        # Pass 1: exact / whitespace-normalized / case-insensitive exact raw slice
        for para in candidates:
            hit, score = self._find_exact_or_ws_slice(para.raw_text, cleaned)
            if hit is not None:
                return EvidenceSpan(
                    source_document_id=para.source_document_id,
                    paragraph_id=para.paragraph_id,
                    locator=para.locator,
                    verbatim_quote=hit,
                    match_score=score,
                    verified=True,
                )

        # Pass 2: high-precision sliding sentence/window match (>= min_score, default 0.85)
        q_norm = re.sub(r"\s+", " ", cleaned).lower()
        best_ratio = 0.0
        best_para: ParagraphRecord | None = None
        best_slice = cleaned

        for para in candidates:
            for sent in self._split_sentences(para.raw_text):
                s_norm = re.sub(r"\s+", " ", sent).lower()
                ratio = difflib.SequenceMatcher(None, q_norm, s_norm).ratio()
                if ratio > best_ratio:
                    best_ratio = ratio
                    best_para = para
                    best_slice = sent
                if len(sent) > len(cleaned) + 20:
                    matcher = difflib.SequenceMatcher(None, q_norm, s_norm)
                    longest = matcher.find_longest_match(0, len(q_norm), 0, len(s_norm))
                    if longest.size >= max(12, int(len(q_norm) * 0.6)):
                        win_start = max(0, longest.b - longest.a)
                        win_end = min(len(sent), win_start + len(cleaned) + 12)
                        window = sent[win_start:win_end].strip()
                        win_ratio = difflib.SequenceMatcher(
                            None, q_norm, re.sub(r"\s+", " ", window).lower()
                        ).ratio()
                        if win_ratio > best_ratio:
                            exact_win, _ = self._find_exact_or_ws_slice(para.raw_text, window)
                            best_ratio = win_ratio
                            best_para = para
                            best_slice = exact_win or sent

        if best_para is not None and best_ratio >= min_score:
            snapped, _ = self._find_exact_or_ws_slice(best_para.raw_text, best_slice)
            return EvidenceSpan(
                source_document_id=best_para.source_document_id,
                paragraph_id=best_para.paragraph_id,
                locator=best_para.locator,
                verbatim_quote=snapped or best_slice,
                match_score=best_ratio,
                verified=True,
            )

        return EvidenceSpan(
            source_document_id=best_para.source_document_id if best_para else doc_hint,
            paragraph_id=best_para.paragraph_id if best_para else pid_hint,
            locator=best_para.locator if best_para else pid_hint,
            verbatim_quote=cleaned,
            match_score=best_ratio,
            verified=False,
        )

    def make_exact_span(self, para: ParagraphRecord, sentence: str = "", limit: int = 220) -> EvidenceSpan:
        raw = para.raw_text
        if sentence and sentence in raw:
            snippet = cut_raw_prefix_word_boundary(sentence, limit)
            if snippet not in raw:
                snippet = cut_raw_prefix_word_boundary(raw, limit)
        else:
            snippet = cut_raw_prefix_word_boundary(raw, limit)
        return EvidenceSpan(
            source_document_id=para.source_document_id,
            paragraph_id=para.paragraph_id,
            locator=para.locator,
            verbatim_quote=snippet,
            match_score=1.0,
            verified=True,
        )
