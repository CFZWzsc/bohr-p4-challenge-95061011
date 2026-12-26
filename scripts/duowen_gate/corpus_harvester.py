"""Gate-C safe multi-format corpus harvester using Python 3.10+ pattern matching."""

from __future__ import annotations

import csv
import hashlib
import html
import importlib
import json
import re
import xml.etree.ElementTree as StdET
import zlib
from collections import deque
from pathlib import Path
from typing import Any

from .protocol_types import (
    ARXIV_PATTERN,
    DOI_PATTERN,
    PMID_PATTERN,
    AnchorSpan,
    DocumentSheet,
)


def _optional_module(module_name: str) -> Any:
    try:
        mod = importlib.import_module(module_name)
        if module_name == "fitz" and hasattr(mod, "TOOLS"):
            try:
                mod.TOOLS.mupdf_display_errors(False)
            except Exception:  # noqa: BLE001
                pass
        return mod
    except ImportError:
        return None


_PYMUPDF = _optional_module("fitz")
_PYPDF_MOD = _optional_module("pypdf")
_DOCX_MOD = _optional_module("docx")
_OPENPYXL_MOD = _optional_module("openpyxl")
_LXML_ET = _optional_module("lxml.etree")

RESERVED_CONTROL_FILES: frozenset[str] = frozenset(
    {
        "case.json",
        "task.md",
        "task.txt",
        "prompt.md",
        "instructions.md",
        "readme.md",
        "comparison-workorder.json",
        "comparison_workorder.json",
        "workorder.json",
        "target-fields.json",
        "desktop.ini",
        "thumbs.db",
        ".ds_store",
    }
)

READABLE_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".pdf",
        ".md",
        ".txt",
        ".tex",
        ".html",
        ".htm",
        ".csv",
        ".tsv",
        ".json",
        ".jsonl",
        ".xml",
        ".docx",
        ".xlsx",
    }
)

HEADING_CUE_RX = re.compile(
    r"^(?:#{1,6}\s+|(?:\d+(?:\.\d+)*)\.?\s+)?("
    r"Abstract|Introduction|Background|Experimental(?:\s+\w+){0,2}|"
    r"Materials?(?:\s+and\s+Methods?)?|Methods?|Protocol|Quantitative\s+Results?|"
    r"Results?(?:\s+and\s+Discussion)?|Discussion|Limitations?|Conclusions?|"
    r"Table\s*\d+|Figure\s*\d+|摘要|引言|实验协议|材料与方法|实验方法|结果|讨论|局限|结论"
    r")\b",
    re.IGNORECASE,
)


def squash_space(raw: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(raw or "")).strip()


def digest_file_sha256(target: Path) -> str:
    return hashlib.sha256(target.read_bytes()).hexdigest()


def load_json_tolerant(target: Path) -> tuple[Any, str | None]:
    if not target.is_file():
        return None, f"file_missing:{target.name}"
    try:
        content = target.read_text(encoding="utf-8-sig")
    except OSError as exc:
        return None, f"io_failure:{target.name}:{exc}"
    stripped = content.strip()
    if not stripped:
        return {}, f"empty_payload:{target.name}"
    try:
        return json.loads(stripped), None
    except ValueError as exc:
        return None, f"json_syntax_error:{target.name}:{exc}"


def normalize_contract_schema(raw_contract: Any) -> dict[str, dict[str, Any]]:
    normalized: dict[str, dict[str, Any]] = {}
    match raw_contract:
        case dict() as mapping:
            for key, spec in mapping.items():
                k_str = str(key).strip()
                if not k_str:
                    continue
                normalized[k_str] = dict(spec) if isinstance(spec, dict) else {"type": "any", "description": str(spec or "")}
        case list() as seq:
            for entry in seq:
                match entry:
                    case str() as label if label.strip():
                        normalized[label.strip()] = {"type": "any", "description": ""}
                    case dict() as obj:
                        k_name = str(obj.get("name") or obj.get("key") or obj.get("field") or "").strip()
                        if k_name:
                            normalized[k_name] = dict(obj)
    return normalized


def collect_citation_tokens(text_blob: str) -> tuple[str, ...]:
    dois = {hit.rstrip(".,;)") for hit in DOI_PATTERN.findall(text_blob)}
    pmids = {f"PMID:{hit}" for hit in PMID_PATTERN.findall(text_blob)}
    arxivs = {f"arXiv:{hit}" for hit in ARXIV_PATTERN.findall(text_blob)}
    return tuple(sorted(dois | pmids | arxivs))


def _number_raw_spans(candidates: list[tuple[int, str, str, str]]) -> tuple[AnchorSpan, ...]:
    filtered = [
        (max(1, int(pg)), (sec or "Main")[:56], kind, squash_space(body))
        for pg, sec, kind, body in candidates
        if len(squash_space(body)) >= 8
    ]
    return tuple(
        AnchorSpan(
            paragraph_id=f"P{idx:03d}",
            page_no=pg,
            section_title=sec,
            span_kind=kind,
            verbatim_text=txt,
        )
        for idx, (pg, sec, kind, txt) in enumerate(filtered, start=1)
    )


def _stdlib_pdf_stream_fallback(pdf_bytes: bytes) -> list[tuple[int, str, str, str]]:
    if not pdf_bytes.lstrip().startswith(b"%PDF-"):
        raise ValueError("missing_pdf_magic_header")
    if b"/Encrypt" in pdf_bytes:
        raise PermissionError("encrypted_pdf_dictionary")
    extracted: list[tuple[int, str, str, str]] = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf_bytes, re.DOTALL):
        raw_stream = match.group(1)
        decoded_blob = raw_stream
        for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
            try:
                decoded_blob = zlib.decompress(raw_stream, wbits)
                break
            except Exception:  # noqa: BLE001
                pass
        latin = decoded_blob.decode("latin-1", errors="ignore")
        tokens = [
            lit.group(1).replace(r"\(", "(").replace(r"\)", ")").replace(r"\\", "\\")
            for lit in re.finditer(r"\(([^()\\]*(?:\\.[^()\\]*)*)\)", latin)
        ]
        joined = squash_space(" ".join(tokens))
        if len(joined) >= 12:
            extracted.append((1, "PDFStream", "paragraph", joined))
    return extracted


class CorpusHarvester:
    """Stateless reader converting `/input` files + workorder into `DocumentSheet` tuples."""

    @classmethod
    def harvest_workspace(cls, input_target: Path, explicit_case: Path | None = None) -> dict[str, Any]:
        if explicit_case is not None and not explicit_case.exists():
            return cls._empty_bundle(str(input_target), [f"missing_case:{explicit_case.name}"])
        if not input_target.exists():
            return cls._empty_bundle(str(input_target), [f"missing_input_dir:{input_target.name}"])

        errors: list[str] = []
        base_dir = input_target.parent if input_target.is_file() else input_target
        case_file = (
            explicit_case
            if (explicit_case and explicit_case.is_file())
            else (input_target if (input_target.is_file() and input_target.name.lower() == "case.json") else (base_dir / "case.json"))
        )
        case_payload, case_err = load_json_tolerant(case_file)
        if case_err and not case_err.startswith("file_missing:"):
            errors.append(case_err)
        case_dict = case_payload if isinstance(case_payload, dict) else {}
        contract_map = normalize_contract_schema(case_dict.get("output_contract"))

        wo_file, wo_dict, wo_err = cls._locate_workorder(base_dir)
        if wo_err:
            errors.append(wo_err)

        task_prose = cls._read_task_prose(base_dir, case_dict)
        resolved_case_id = str(case_dict.get("case_id") or wo_dict.get("case_id") or "unspecified_case").strip()

        excluded_paths = {
            p.resolve()
            for p in (case_file, wo_file, base_dir / "task.md", base_dir / "task.txt", base_dir / "prompt.md")
            if p is not None and p.is_file()
        }
        candidate_files = [
            item
            for item in (sorted(base_dir.rglob("*")) if base_dir.is_dir() else [])
            if item.is_file()
            and item.resolve() not in excluded_paths
            and not any(part.startswith(".") or part == "__pycache__" for part in item.relative_to(base_dir).parts)
            and item.name.lower() not in RESERVED_CONTROL_FILES
            and not item.name.lower().startswith("agent_judgement")
            and item.suffix.lower() in READABLE_EXTENSIONS
        ]
        sheets = cls._bind_documents(base_dir, candidate_files, wo_dict, case_dict)
        duplicates = cls._find_multiversion_clusters(sheets)

        known_citations = set().union(
            *(sh.detected_citations for sh in sheets),
            collect_citation_tokens(json.dumps(case_dict, ensure_ascii=False)),
            collect_citation_tokens(json.dumps(wo_dict, ensure_ascii=False)),
            collect_citation_tokens(task_prose),
        )

        return {
            "input_dir": str(base_dir),
            "case_id": resolved_case_id,
            "case_obj": case_dict,
            "output_contract": contract_map,
            "raw_output_contract": case_dict.get("output_contract"),
            "workorder_path": wo_file.relative_to(base_dir).as_posix() if wo_file else None,
            "workorder_obj": wo_dict,
            "task_text": task_prose,
            "documents": sheets,
            "duplicate_groups": duplicates,
            "input_errors": errors,
            "known_identifiers": sorted(known_citations),
        }

    @staticmethod
    def _empty_bundle(in_dir: str, errs: list[str]) -> dict[str, Any]:
        return {
            "input_dir": in_dir,
            "case_id": "missing_input",
            "case_obj": {},
            "output_contract": {},
            "raw_output_contract": None,
            "workorder_path": None,
            "workorder_obj": {},
            "task_text": "",
            "documents": (),
            "duplicate_groups": [],
            "input_errors": errs,
            "known_identifiers": [],
        }

    @staticmethod
    def _locate_workorder(base_dir: Path) -> tuple[Path | None, dict[str, Any], str | None]:
        direct_hits = [base_dir / n for n in ("comparison-workorder.json", "comparison_workorder.json", "workorder.json") if (base_dir / n).is_file()]
        glob_hits = [p for p in sorted(base_dir.rglob("*.json")) if "workorder" in p.name.lower()] if not direct_hits and base_dir.is_dir() else []
        chosen = (direct_hits or glob_hits or [None])[0]
        if chosen is None:
            return None, {}, None
        obj, err = load_json_tolerant(chosen)
        return chosen, (obj if isinstance(obj, dict) else {}), err

    @staticmethod
    def _read_task_prose(base_dir: Path, case_dict: dict[str, Any]) -> str:
        for fname in ("task.md", "task.txt", "prompt.md", "instructions.md"):
            fpath = base_dir / fname
            if fpath.is_file():
                return fpath.read_text(encoding="utf-8-sig", errors="replace")[:8000]
        return str(case_dict.get("task_instruction") or "")[:8000]

    @classmethod
    def _bind_documents(
        cls,
        base_dir: Path,
        files_on_disk: list[Path],
        wo_dict: dict[str, Any],
        case_dict: dict[str, Any],
    ) -> tuple[DocumentSheet, ...]:
        wo_records = next(
            (
                [x if isinstance(x, dict) else {"filename": str(x)} for x in wo_dict[k]]
                for k in ("documents", "papers", "corpus", "studies", "sources", "files")
                if isinstance(wo_dict.get(k), list)
            ),
            [],
        )

        claimed_paths: set[Path] = set()
        taken_ids: set[str] = set()
        sheets: list[DocumentSheet] = []

        for idx, rec in enumerate(wo_records, start=1):
            doc_id = cls._pick_doc_id(rec, idx, taken_ids)
            taken_ids.add(doc_id)
            hint_file = cls._pick_filename(rec)
            matched = cls._resolve_file_hint(base_dir, files_on_disk, claimed_paths, hint_file)

            if matched is not None:
                claimed_paths.add(matched.resolve())
                sheets.append(cls._parse_disk_file(base_dir, matched, doc_id, rec))
                continue

            inline_txt = str(rec.get("text") or rec.get("content") or rec.get("abstract") or rec.get("body") or "").strip()
            if len(inline_txt) >= 12:
                spans = _number_raw_spans([(1, "Inline", "paragraph", blk) for blk in re.split(r"\n\s*\n", inline_txt)])
                raw_b = inline_txt.encode("utf-8")
                sheets.append(
                    DocumentSheet(
                        source_document_id=doc_id,
                        filename=hint_file or f"inline_{doc_id}.txt",
                        rel_path=hint_file or f"inline:{doc_id}",
                        extension=".txt",
                        sha256_hex=hashlib.sha256(raw_b).hexdigest(),
                        byte_length=len(raw_b),
                        parse_state="ok" if spans else "empty_text",
                        parse_detail="",
                        page_total=1,
                        spans=spans,
                        workorder_meta=rec,
                        detected_citations=collect_citation_tokens(inline_txt),
                    )
                )
            else:
                label = hint_file or f"missing_{doc_id}"
                sheets.append(
                    DocumentSheet(
                        source_document_id=doc_id,
                        filename=Path(label).name,
                        rel_path=label,
                        extension=Path(label).suffix.lower(),
                        sha256_hex="",
                        byte_length=0,
                        parse_state="missing_file",
                        parse_detail=f"比较工单声明的语料文件不存在: {label}",
                        page_total=0,
                        spans=(),
                        workorder_meta=rec,
                        detected_citations=(),
                    )
                )

        for fpath in files_on_disk:
            if fpath.resolve() in claimed_paths:
                continue
            seq_no = len(sheets) + 1
            stem_clean = re.sub(r"[^A-Za-z0-9_\-]", "_", fpath.stem)[:36] or f"DOC-{seq_no:02d}"
            doc_id = stem_clean if stem_clean not in taken_ids else f"DOC-{seq_no:02d}_{stem_clean[:24]}"
            taken_ids.add(doc_id)
            sheets.append(cls._parse_disk_file(base_dir, fpath, doc_id, {}))

        if not sheets:
            inline_arr = next(
                (case_dict[k] for k in ("documents", "papers", "corpus") if isinstance(case_dict.get(k), list)),
                [],
            )
            for idx, item in enumerate(inline_arr, start=1):
                if not isinstance(item, dict):
                    continue
                body = str(item.get("text") or item.get("content") or item.get("abstract") or "").strip()
                if len(body) < 12:
                    continue
                did = cls._pick_doc_id(item, idx, taken_ids)
                taken_ids.add(did)
                spans = _number_raw_spans([(1, "Inline", "paragraph", b) for b in re.split(r"\n\s*\n", body)])
                rb = body.encode("utf-8")
                sheets.append(
                    DocumentSheet(
                        source_document_id=did,
                        filename=f"inline_{did}.txt",
                        rel_path=f"inline:{did}",
                        extension=".txt",
                        sha256_hex=hashlib.sha256(rb).hexdigest(),
                        byte_length=len(rb),
                        parse_state="ok" if spans else "empty_text",
                        parse_detail="",
                        page_total=1,
                        spans=spans,
                        workorder_meta=item,
                        detected_citations=collect_citation_tokens(body),
                    )
                )

        return tuple(sheets)

    @staticmethod
    def _pick_doc_id(rec: dict[str, Any], fallback_idx: int, taken: set[str]) -> str:
        raw_id = next(
            (
                str(rec[k]).strip()
                for k in ("source_document_id", "document_id", "doc_id", "paper_id", "source_id", "id")
                if isinstance(rec.get(k), str) and str(rec[k]).strip()
            ),
            "",
        )
        if not raw_id:
            fname = CorpusHarvester._pick_filename(rec)
            raw_id = Path(fname).stem if fname else f"DOC-{fallback_idx:02d}"
        return raw_id if raw_id not in taken else f"{raw_id}-{fallback_idx}"

    @staticmethod
    def _pick_filename(rec: dict[str, Any]) -> str:
        return next(
            (
                str(rec[k]).strip().replace("\\", "/")
                for k in ("filename", "file", "path", "rel_path", "source_file", "name")
                if isinstance(rec.get(k), str) and str(rec[k]).strip()
            ),
            "",
        )

    @staticmethod
    def _resolve_file_hint(base_dir: Path, candidates: list[Path], claimed: set[Path], hint: str) -> Path | None:
        if not hint:
            return None
        h_low, h_name, h_stem = hint.lower(), Path(hint).name.lower(), Path(hint).stem.lower()
        exact = next(
            (
                f
                for f in candidates
                if f.resolve() not in claimed
                and (f.relative_to(base_dir).as_posix().lower() == h_low or f.name.lower() == h_name)
            ),
            None,
        )
        if exact is not None:
            return exact
        return next((f for f in candidates if f.resolve() not in claimed and f.stem.lower() == h_stem), None)

    @classmethod
    def _parse_disk_file(cls, base_dir: Path, fpath: Path, doc_id: str, wo_meta: dict[str, Any]) -> DocumentSheet:
        ext = fpath.suffix.lower()
        sz = fpath.stat().st_size
        if sz == 0:
            return DocumentSheet(
                source_document_id=doc_id,
                filename=fpath.name,
                rel_path=fpath.relative_to(base_dir).as_posix(),
                extension=ext,
                sha256_hex=digest_file_sha256(fpath),
                byte_length=0,
                parse_state="empty_text",
                parse_detail="0字节空文件",
                page_total=0,
                spans=(),
                workorder_meta=wo_meta,
                detected_citations=(),
            )

        match ext:
            case ".pdf":
                spans, pages, state, note = cls._read_pdf(fpath)
            case ".md" | ".txt" | ".tex" | ".html" | ".htm":
                spans, pages, state, note = cls._read_prose(fpath)
            case ".csv" | ".tsv":
                spans, pages, state, note = cls._read_tabular(fpath)
            case ".json" | ".jsonl":
                spans, pages, state, note = cls._read_structured_json(fpath)
            case ".docx":
                spans, pages, state, note = cls._read_docx(fpath)
            case ".xlsx":
                spans, pages, state, note = cls._read_xlsx(fpath)
            case ".xml":
                spans, pages, state, note = cls._read_xml(fpath)
            case _:
                spans, pages, state, note = (), 0, "unsupported", f"不支持的语料格式:{ext}"

        joined = "\n".join(sp.verbatim_text for sp in spans)
        return DocumentSheet(
            source_document_id=doc_id,
            filename=fpath.name,
            rel_path=fpath.relative_to(base_dir).as_posix(),
            extension=ext,
            sha256_hex=digest_file_sha256(fpath),
            byte_length=sz,
            parse_state=state,
            parse_detail=note,
            page_total=pages,
            spans=spans,
            workorder_meta=wo_meta,
            detected_citations=collect_citation_tokens(joined),
        )

    @staticmethod
    def _read_pdf(fpath: Path) -> tuple[tuple[AnchorSpan, ...], int, str, str]:
        raw_bytes = fpath.read_bytes()
        if not raw_bytes[:1024].lstrip().startswith(b"%PDF-"):
            return (), 0, "corrupt", "文件头缺少%PDF-标识，PDF损坏"

        if _PYMUPDF is not None:
            try:
                pdf_doc = _PYMUPDF.open(stream=raw_bytes, filetype="pdf")
            except Exception as exc:  # noqa: BLE001
                return (), 0, "corrupt", f"PDF解析器打开失败:{exc}"
            try:
                if pdf_doc.is_encrypted and not pdf_doc.authenticate(""):
                    return (), len(pdf_doc), "encrypted", "PDF受密码加密保护"
                page_cnt = len(pdf_doc)
                chunks: list[tuple[int, str, str, str]] = []
                active_sec = "Main"
                for pno in range(page_cnt):
                    ordered = sorted(pdf_doc.load_page(pno).get_text("blocks"), key=lambda b: (round(b[1] / 13.0), b[0]))
                    for blk in ordered:
                        line_txt = squash_space(str(blk[4] or ""))
                        if len(line_txt) >= 10:
                            if HEADING_CUE_RX.match(line_txt) and len(line_txt) <= 88:
                                active_sec = line_txt[:56]
                            chunks.append((pno + 1, active_sec, "paragraph", line_txt))
                char_sum = sum(len(c[3]) for c in chunks)
                if page_cnt > 0 and char_sum < 40:
                    return (), page_cnt, "scanned_no_text", f"PDF共{page_cnt}页但无可用文本层"
                spans = _number_raw_spans(chunks)
                return spans, page_cnt, ("ok" if spans else "empty_text"), ""
            finally:
                pdf_doc.close()

        if _PYPDF_MOD is not None:
            try:
                rd = _PYPDF_MOD.PdfReader(str(fpath))
                if rd.is_encrypted:
                    return (), len(rd.pages), "encrypted", "PDF受密码加密保护(pypdf)"
                chunks = [
                    (pno + 1, "Main", "paragraph", squash_space(seg))
                    for pno, pg in enumerate(rd.pages)
                    for seg in re.split(r"\n\s*\n", pg.extract_text() or "")
                    if len(squash_space(seg)) >= 10
                ]
                if len(rd.pages) > 0 and sum(len(c[3]) for c in chunks) < 40:
                    return (), len(rd.pages), "scanned_no_text", "PDF无可用文本层"
                spans = _number_raw_spans(chunks)
                return spans, len(rd.pages), ("ok" if spans else "empty_text"), ""
            except Exception as exc:  # noqa: BLE001
                return (), 0, "corrupt", f"pypdf提取失败:{exc}"

        try:
            fallback_chunks = _stdlib_pdf_stream_fallback(raw_bytes)
        except PermissionError:
            return (), 0, "encrypted", "PDF含加密字典"
        except ValueError as exc:
            return (), 0, "corrupt", str(exc)
        spans = _number_raw_spans(fallback_chunks)
        return (spans, 1, "ok", "") if spans else ((), 1, "scanned_no_text", "未检出可读文本层")

    @staticmethod
    def _read_prose(fpath: Path) -> tuple[tuple[AnchorSpan, ...], int, str, str]:
        raw = fpath.read_text(encoding="utf-8-sig", errors="replace")
        if not raw.strip():
            return (), 1, "empty_text", "文本内容为空"
        ext = fpath.suffix.lower()
        if ext in {".html", ".htm"}:
            raw = re.sub(r"(?is)<(script|style).*?>.*?</\1>", "\n", raw)
            raw = re.sub(r"(?i)</(p|div|li|tr|h[1-6]|section|br)\s*>", "\n\n", raw)
            raw = re.sub(r"<[^>]+>", " ", raw)

        sec_name = "Header"
        acc: list[str] = []
        raw_spans: list[tuple[int, str, str, str]] = []
        for ln in raw.splitlines() + [""]:
            stripped = ln.strip()
            if not stripped:
                if acc:
                    raw_spans.append((1, sec_name, "paragraph", " ".join(acc)))
                    acc.clear()
                continue
            if stripped.startswith("#"):
                if acc:
                    raw_spans.append((1, sec_name, "paragraph", " ".join(acc)))
                    acc.clear()
                sec_name = stripped.lstrip("#").strip()[:56] or sec_name
                raw_spans.append((1, sec_name, "heading", sec_name))
            elif stripped.startswith("|") and stripped.count("|") >= 2:
                if acc:
                    raw_spans.append((1, sec_name, "paragraph", " ".join(acc)))
                    acc.clear()
                if not re.match(r"^\|[\s\-:|]+\|?$", stripped):
                    raw_spans.append((1, sec_name, "table_row", stripped))
            else:
                acc.append(stripped)

        spans = _number_raw_spans(raw_spans)
        return spans, 1, ("ok" if spans else "empty_text"), ""

    @staticmethod
    def _read_tabular(fpath: Path) -> tuple[tuple[AnchorSpan, ...], int, str, str]:
        sep = "\t" if fpath.suffix.lower() == ".tsv" else ","
        with fpath.open("r", encoding="utf-8-sig", errors="replace", newline="") as fh:
            grid = list(csv.reader(fh, delimiter=sep))
        if not grid:
            return (), 1, "empty_text", "空表格"
        cols = [squash_space(c) for c in grid[0]]
        raw_spans = [(1, "Columns", "table_header", " | ".join(cols))] + [
            (
                1,
                f"Row{r_idx}",
                "table_row",
                "; ".join(
                    f"{cols[i] if i < len(cols) and cols[i] else f'col_{i+1}'}={squash_space(cell)}"
                    for i, cell in enumerate(row)
                    if squash_space(cell)
                ),
            )
            for r_idx, row in enumerate(grid[1:220], start=1)
            if any(squash_space(c) for c in row)
        ]
        spans = _number_raw_spans(raw_spans)
        return spans, 1, ("ok" if spans else "empty_text"), ""

    @staticmethod
    def _read_structured_json(fpath: Path) -> tuple[tuple[AnchorSpan, ...], int, str, str]:
        txt = fpath.read_text(encoding="utf-8-sig", errors="replace")
        if not txt.strip():
            return (), 1, "empty_text", "空JSON"
        raw_spans: list[tuple[int, str, str, str]] = []
        queue: deque[tuple[str, Any]] = deque()
        if fpath.suffix.lower() == ".jsonl":
            for idx, ln in enumerate(txt.splitlines()[:200], start=1):
                if ln.strip():
                    try:
                        queue.append((f"Line{idx}", json.loads(ln)))
                    except ValueError:
                        raw_spans.append((1, f"Line{idx}", "paragraph", ln.strip()))
        else:
            try:
                queue.append(("JSON", json.loads(txt)))
            except ValueError as exc:
                return (), 0, "corrupt", f"JSON格式损坏:{exc}"

        visited = 0
        while queue and visited < 600:
            visited += 1
            label, node = queue.popleft()
            match node:
                case dict() as mp:
                    for k, v in mp.items():
                        k_tag = str(k)[:48]
                        if isinstance(v, (str, int, float, bool)):
                            sv = squash_space(str(v))
                            if sv:
                                raw_spans.append((1, k_tag, "record_field", f"{k}: {sv}"))
                        else:
                            queue.append((k_tag, v))
                case list() as seq:
                    if seq and all(isinstance(x, (str, int, float)) for x in seq):
                        raw_spans.append((1, label, "record_field", f"{label}: {', '.join(squash_space(str(x)) for x in seq)}"))
                    else:
                        for elem in seq[:120]:
                            queue.append((label, elem))
                case str() as s_val:
                    raw_spans.append((1, label, "paragraph", s_val))

        spans = _number_raw_spans(raw_spans)
        return spans, 1, ("ok" if spans else "empty_text"), ""

    @staticmethod
    def _read_docx(fpath: Path) -> tuple[tuple[AnchorSpan, ...], int, str, str]:
        if _DOCX_MOD is None:
            return (), 0, "unsupported", "环境未提供python-docx"
        try:
            doc = _DOCX_MOD.Document(str(fpath))
        except Exception as exc:  # noqa: BLE001
            return (), 0, "corrupt", f"DOCX损坏:{exc}"
        p_spans = [(1, "DocxBody", "paragraph", squash_space(p.text)) for p in doc.paragraphs if squash_space(p.text)]
        t_spans = [
            (1, f"Tbl{ti}R{ri}", "table_row", " | ".join(squash_space(c.text) for c in row.cells))
            for ti, tbl in enumerate(doc.tables, start=1)
            for ri, row in enumerate(tbl.rows, start=1)
            if any(squash_space(c.text) for c in row.cells)
        ]
        spans = _number_raw_spans(p_spans + t_spans)
        return spans, 1, ("ok" if spans else "empty_text"), ""

    @staticmethod
    def _read_xlsx(fpath: Path) -> tuple[tuple[AnchorSpan, ...], int, str, str]:
        if _OPENPYXL_MOD is None:
            return (), 0, "unsupported", "环境未提供openpyxl"
        try:
            wb = _OPENPYXL_MOD.load_workbook(str(fpath), read_only=True, data_only=True)
        except Exception as exc:  # noqa: BLE001
            return (), 0, "corrupt", f"XLSX损坏:{exc}"
        raw_spans: list[tuple[int, str, str, str]] = []
        try:
            for sname in wb.sheetnames[:6]:
                rows = list(wb[sname].iter_rows(values_only=True, max_row=180))
                if not rows:
                    continue
                hdr = [squash_space(str(c or "")) for c in rows[0]]
                raw_spans.extend(
                    (
                        1,
                        f"{sname}:R{ri}",
                        "table_row",
                        "; ".join(
                            f"{hdr[i] if i < len(hdr) and hdr[i] else f'C{i+1}'}={squash_space(str(v))}"
                            for i, v in enumerate(row)
                            if v is not None and squash_space(str(v))
                        ),
                    )
                    for ri, row in enumerate(rows[1:], start=1)
                )
        finally:
            wb.close()
        spans = _number_raw_spans(raw_spans)
        return spans, 1, ("ok" if spans else "empty_text"), ""

    @staticmethod
    def _read_xml(fpath: Path) -> tuple[tuple[AnchorSpan, ...], int, str, str]:
        try:
            blob = fpath.read_bytes()
            root = _LXML_ET.fromstring(blob) if _LXML_ET is not None else StdET.fromstring(blob)
        except Exception as exc:  # noqa: BLE001
            return (), 0, "corrupt", f"XML解析失败:{exc}"
        raw_spans = [
            (
                1,
                str(node.tag).split("}")[-1][:48],
                "record_field",
                squash_space("".join(node.itertext())) if len(list(node)) == 0 else squash_space(node.text or ""),
            )
            for node in root.iter()
        ]
        spans = _number_raw_spans(raw_spans)
        return spans, 1, ("ok" if spans else "empty_text"), ""

    @staticmethod
    def _find_multiversion_clusters(sheets: tuple[DocumentSheet, ...]) -> list[dict[str, Any]]:
        usable = [s for s in sheets if s.is_usable]
        grams_by_id = {
            sh.source_document_id: (
                {" ".join(w[k : k + 5]) for k in range(len(w) - 4)} if len(w) >= 5 else set(w)
            )
            for sh in usable
            for w in [re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]", sh.joined_body().lower())]
        }
        clusters: list[dict[str, Any]] = []
        for idx_a, sa in enumerate(usable):
            for sb in usable[idx_a + 1 :]:
                if sa.sha256_hex and sa.sha256_hex == sb.sha256_hex:
                    clusters.append(
                        {
                            "kind": "identical_sha256_duplicate",
                            "primary_document_id": sa.source_document_id,
                            "duplicate_document_id": sb.source_document_id,
                            "similarity": 1.0,
                            "detail": f"{sa.filename} 与 {sb.filename} 二进制哈希完全相同，已标记副本避免重复计入独立样本。",
                        }
                    )
                    continue
                ga, gb = grams_by_id[sa.source_document_id], grams_by_id[sb.source_document_id]
                overlap = (len(ga & gb) / max(1, len(ga | gb))) if (ga and gb) else 0.0
                if overlap >= 0.84:
                    clusters.append(
                        {
                            "kind": "multiversion_near_duplicate",
                            "primary_document_id": sa.source_document_id,
                            "duplicate_document_id": sb.source_document_id,
                            "similarity": round(overlap, 4),
                            "detail": f"{sa.filename} 与 {sb.filename} 5-gram 重叠率 {overlap:.2f} >= 0.84，疑似同一研究多版本。",
                        }
                    )
        return clusters
