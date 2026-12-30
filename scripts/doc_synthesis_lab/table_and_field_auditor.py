"""Clean-room tabular locator extractor, custom target-field matcher, coverage builder and self-checker."""

from __future__ import annotations

import csv
import io
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from .schema_models import (
    ContractFieldSpec,
    CustomFieldRecord,
    ExtractedTable,
    ManifestDoc,
    PaperRecord,
    ParagraphRecord,
    RunStatus,
    SynthesisBundle,
    TableRowRecord,
    VALID_STATUS_STRINGS,
    cut_raw_prefix_word_boundary,
    cut_word_boundary,
)

_MD_DIVIDER_RX = re.compile(r"^\s*\|?(?:\s*:?-{2,}:?\s*\|)+\s*:?-{2,}:?\s*\|?\s*$")
_NEGATION_RX = re.compile(
    r"\b(?:not\s+reported|was\s+not\s+reported|were\s+not\s+reported|unreported|omitted|"
    r"not\s+measured|not\s+stated|not\s+provided|no\s+data|none\s+reported|absent)\b|"
    r"未(?:报告|给出|提供|说明|测定|提及)|没有(?:报告|给出|测定|说明)",
    re.I,
)
_QUALIFIER_RX = re.compile(
    r"\b(?:after\s+\d+\s+cycles?|residual|subsequently|following|stability|reusability|post-?cycling|deactivation)\b|"
    r"循环后|残余|稳定性",
    re.I,
)
_SCALAR_UNIT_RX = re.compile(
    r"([-+]?\d+(?:\.\d+)?(?:e[+-]?\d+)?)\s*"
    r"(%|wt%|mol%|mS/cm|S/cm|ohm[·*]cm\^?2|Ω[·*]cm\^?2|mg/mL|mg/L|g/L|mg/cm2|mA/cm2|A/g|mA/g|mAh/g|Wh/kg|"
    r"min\^-?1|h\^-?1|s\^-?1|umol/g/h|mmol/g/h|mg/g|mV/dec|mV|MPa|GPa|kPa|Pa|°C|℃|nm|µm|μm|um|mm|cm|m|"
    r"kg|mg|g|mM|µM|μM|nM|mL|µL|μL|L|eV|keV|mW|W|V|A|Hz|kHz|MHz|GHz|ms|min|h|s|K)?",
    re.I,
)
_STATISTIC_RX = re.compile(
    r"\b(?:mean|median|average|SD|SEM|std|CI|p\s*[<=>]\s*0?\.\d+|R\^?2\s*=\s*[\d.]+|n\s*=\s*\d+|IC50|EC50|HR|OR|RR|AUC)\b",
    re.I,
)
_CONDITION_RX = re.compile(
    r"\b(?:at|under|within|after|during|in)\s+[^,;.]{3,55}",
    re.I,
)
_COMPARATOR_RX = re.compile(
    r"\b(?:vs\.?|versus|compared\s+(?:with|to)|higher\s+than|lower\s+than|relative\s+to|control|baseline)\s+[^,;.]{2,45}",
    re.I,
)
_PRESERVE_NUM_RX = re.compile(r"(?<![\w.])[-+]?\d+(?:\.\d+)?(?:e[+-]?\d+)?(?![\w.])")
_PRESERVE_CITE_RX = re.compile(
    r"\[\s*\d+(?:\s*[,;–-]\s*\d+)*\s*\]|\(\s*[A-Z][A-Za-z-]+\s+(?:et\s+al\.?,\s*)?\d{4}[a-z]?\s*\)"
)
_PRESERVE_FIG_RX = re.compile(r"\b(?:Fig(?:ure)?\.?|Table|Eq(?:uation)?\.?)\s*[A-Z]?\d+(?:\.\d+)?|图\s*\d+|表\s*\d+", re.I)
_PRESERVE_UNIT_RX = re.compile(
    r"\b\d+(?:\.\d+)?(?:e[+-]?\d+)?\s*(?:%|wt%|mS/cm|S/cm|mg/L|g/L|mg/cm2|mA/cm2|A/g|mAh/g|min\^-?1|°C|℃|nm|µm|um|mm|cm|MPa|GPa|mV|eV|min|h|ms)\b"
)
_HEADING_RX = re.compile(
    r"^(?:#{1,6}\s+\S|\d+(?:\.\d+)*[.、]?\s+\S|(?:第[一二三四五六七八九十百\d]+[章节部分]|[一二三四五六七八九十]+[、.．])\s*\S)"
)

_STOP_WORDS: frozenset[str] = frozenset({
    "the", "a", "an", "of", "in", "on", "at", "to", "for", "with", "and", "or", "is", "are",
    "was", "were", "by", "as", "that", "this", "from", "per", "via", "after", "before", "during",
    "what", "which", "how", "value", "result", "number", "data", "level", "metric", "parameter",
    "的", "了", "和", "与", "是", "在", "数值", "结果", "指标", "参数",
})

_ANSWER_STATUS_MAP: dict[str, str] = {
    "reported": "answered",
    "source_conflict": "partial",
    "extraction_failed": "partial",
    "not_reported": "insufficient_evidence",
}


def _stem_token(word: str) -> str:
    low = word.lower().strip("-_")
    if len(low) <= 3:
        return low
    for suffix in ("ization", "ation", "ment", "ness", "ing", "ies", "ed", "es", "ly", "s"):
        if len(low) > len(suffix) + 2 and low.endswith(suffix):
            if suffix == "ies":
                return low[:-3] + "y"
            return low[: -len(suffix)]
    return low


def _extract_keywords(phrase: str) -> list[str]:
    found: list[str] = []
    for m in re.finditer(r"[A-Za-z][A-Za-z0-9\-]{1,}|[\u4e00-\u9fff]{2,}", phrase or ""):
        raw = m.group(0).lower()
        if raw in _STOP_WORDS:
            continue
        stemmed = _stem_token(raw)
        if stemmed and stemmed not in found:
            found.append(stemmed)
    return found


def _text_has_stem(text: str, stem: str) -> bool:
    if not stem:
        return False
    for m in re.finditer(r"[A-Za-z][A-Za-z0-9\-]{1,}|[\u4e00-\u9fff]{2,}", text or ""):
        tok = _stem_token(m.group(0))
        if tok == stem or (len(stem) >= 4 and (tok.startswith(stem) or stem.startswith(tok))):
            return True
    return False


def _numeric_signature(val_str: str) -> str:
    m = re.match(r"^\s*([-+]?\d+(?:\.\d+)?(?:e[+-]?\d+)?)", str(val_str or ""), re.I)
    if not m:
        return str(val_str or "").strip().lower()
    try:
        return f"{float(m.group(1)):.6g}"
    except ValueError:
        return m.group(1).lower()


@dataclass(slots=True)
class _FieldCandidate:
    source_document_id: str
    paragraph_id: str
    quote: str
    value: str
    unit: str
    statistic: str
    condition: str
    comparator: str
    score: float
    negated: bool
    qualified: bool
    table_id: str = ""
    row_index: int = -1
    column_index: int = -1
    column_name: str = ""
    line_start: int = -1


class TabularInspector:
    """Extracts Markdown pipe tables and CSV/TSV blocks with exact file line & cell coordinates."""

    def extract_tables(
        self,
        raw_by_doc: dict[str, str],
        paras_by_doc: dict[str, list[ParagraphRecord]],
        filenames_by_doc: dict[str, str],
    ) -> list[ExtractedTable]:
        tables: list[ExtractedTable] = []
        seq = 0
        for doc_id, raw_text in raw_by_doc.items():
            if not raw_text.strip():
                continue
            fname = filenames_by_doc.get(doc_id, "")
            ext = fname.rsplit(".", 1)[-1].lower() if "." in fname else ""
            para_spans = self._index_paragraph_lines(raw_text, paras_by_doc.get(doc_id, []))
            found_blocks = self._scan_markdown_tables(doc_id, raw_text, para_spans)
            if ext in ("csv", "tsv"):
                found_blocks.extend(self._scan_delimited_file(doc_id, raw_text, "\t" if ext == "tsv" else ",", para_spans))
            for tbl in found_blocks:
                seq += 1
                tbl.table_id = f"T{seq:02d}"
                tables.append(tbl)
        return tables

    @staticmethod
    def _index_paragraph_lines(raw_text: str, paras: list[ParagraphRecord]) -> list[tuple[int, int, str]]:
        spans: list[tuple[int, int, str]] = []
        lines = raw_text.splitlines()
        cursor = 0
        for para in paras:
            first_line = (para.raw_text.splitlines() or [""])[0].strip()
            matched_idx = -1
            if first_line:
                for idx in range(cursor, len(lines)):
                    if first_line[:40] in lines[idx]:
                        matched_idx = idx
                        break
            if matched_idx >= 0:
                span_len = max(1, len(para.raw_text.splitlines()))
                spans.append((matched_idx + 1, matched_idx + span_len, para.paragraph_id))
                cursor = matched_idx + 1
        return spans

    @staticmethod
    def _lookup_pid(line_no: int, spans: list[tuple[int, int, str]]) -> str:
        for lo, hi, pid in spans:
            if lo <= line_no <= hi:
                return pid
        return spans[0][2] if spans else ""

    @staticmethod
    def _split_pipe_row(line: str) -> list[str]:
        body = line.strip()
        if body.startswith("|"):
            body = body[1:]
        if body.endswith("|"):
            body = body[:-1]
        return [c.strip() for c in body.split("|")]

    def _scan_markdown_tables(
        self,
        doc_id: str,
        raw_text: str,
        para_spans: list[tuple[int, int, str]],
    ) -> list[ExtractedTable]:
        lines = raw_text.splitlines()
        out: list[ExtractedTable] = []
        i = 0
        total = len(lines)
        while i < total:
            ln = lines[i]
            if ln.count("|") >= 2 and i + 1 < total and _MD_DIVIDER_RX.match(lines[i + 1]):
                header = self._split_pipe_row(ln)
                if len(header) >= 2:
                    rows: list[TableRowRecord] = []
                    j = i + 2
                    while j < total and lines[j].count("|") >= 2:
                        if not _MD_DIVIDER_RX.match(lines[j]):
                            cells = self._split_pipe_row(lines[j])
                            rows.append(
                                TableRowRecord(
                                    row_index=len(rows),
                                    cells=cells,
                                    raw_line=lines[j].strip(),
                                    line_start=j + 1,
                                    paragraph_id=self._lookup_pid(j + 1, para_spans),
                                )
                            )
                        j += 1
                    caption = lines[i - 1].strip() if i > 0 and lines[i - 1].strip() else ln.strip()
                    out.append(
                        ExtractedTable(
                            table_id="",
                            source_document_id=doc_id,
                            kind="markdown",
                            caption=caption,
                            header=header,
                            rows=rows,
                            line_start=i + 1,
                        )
                    )
                    i = j
                    continue
            i += 1
        return out

    def _scan_delimited_file(
        self,
        doc_id: str,
        raw_text: str,
        delim: str,
        para_spans: list[tuple[int, int, str]],
    ) -> list[ExtractedTable]:
        reader = csv.reader(io.StringIO(raw_text), delimiter=delim)
        raw_rows = [(idx + 1, row) for idx, row in enumerate(reader) if any(c.strip() for c in row)]
        if len(raw_rows) < 2:
            return []
        header = [c.strip() for c in raw_rows[0][1]]
        if len(header) < 2:
            return []
        rows: list[TableRowRecord] = []
        for line_no, cells in raw_rows[1:120]:
            cleaned = [c.strip() for c in cells]
            rows.append(
                TableRowRecord(
                    row_index=len(rows),
                    cells=cleaned,
                    raw_line=delim.join(cleaned),
                    line_start=line_no,
                    paragraph_id=self._lookup_pid(line_no, para_spans),
                )
            )
        return [
            ExtractedTable(
                table_id="",
                source_document_id=doc_id,
                kind="csv" if delim == "," else "tsv",
                caption=" | ".join(header),
                header=header,
                rows=rows,
                line_start=raw_rows[0][0],
            )
        ]


class TargetFieldMatcher:
    """Handles custom workorder fields / target-fields.json plus text-vs-table & intra-table conflict audits."""

    def extract_requested_fields(
        self,
        target_specs: list[dict[str, Any]],
        paragraphs: list[ParagraphRecord],
        tables: list[ExtractedTable],
    ) -> tuple[list[CustomFieldRecord], list[dict[str, Any]], list[dict[str, Any]]]:
        records: list[CustomFieldRecord] = []
        table_conflicts: list[dict[str, Any]] = []
        value_conflicts: list[dict[str, Any]] = []

        for idx, spec in enumerate(target_specs, start=1):
            fid = str(spec.get("field_id") or spec.get("id") or spec.get("name") or f"field_{idx:02d}").strip()
            desc = str(spec.get("description") or spec.get("label") or spec.get("question") or fid).strip()
            expected_unit = str(spec.get("unit") or spec.get("expected_unit") or "").strip()

            prose_cands = self._search_prose(desc, expected_unit, paragraphs)
            tbl_cands = self._search_tables(desc, expected_unit, tables)
            all_cands = sorted(
                prose_cands + tbl_cands,
                key=lambda c: (-c.score, c.qualified, 0 if not c.table_id else 1),
            )

            # Intra-table same-slot conflict audit
            slot_groups: dict[tuple[str, str], list[_FieldCandidate]] = defaultdict(list)
            for tc in tbl_cands:
                if tc.value and not tc.qualified:
                    slot_groups[(tc.table_id, f"{tc.column_name}:{tc.row_index}")].append(tc)
            for (tid, slot), group in slot_groups.items():
                sigs = {_numeric_signature(g.value) for g in group if g.value}
                if len(sigs) > 1:
                    table_conflicts.append({
                        "field_id": fid,
                        "table_id": tid,
                        "slot": slot,
                        "values": [g.value for g in group[:4]],
                        "detail": "Multiple divergent values found in the same table slot",
                    })

            record = self._decide_field_record(fid, desc, all_cands)
            records.append(record)

            # Text-vs-table numeric mismatch check
            if record.field_status == "reported" and record.value is not None:
                ref_sig = _numeric_signature(str(record.value))
                for tc in tbl_cands:
                    if tc.qualified or not tc.value:
                        continue
                    if _numeric_signature(tc.value) != ref_sig:
                        value_conflicts.append({
                            "field_id": fid,
                            "source_document_id": tc.source_document_id,
                            "text_value": record.value,
                            "table_value": tc.value,
                            "table_id": tc.table_id,
                            "row_index": tc.row_index,
                            "column_name": tc.column_name,
                            "line_start": tc.line_start,
                            "detail": "Prose value and unqualified table cell value disagree",
                        })
                        break

        return records, table_conflicts, value_conflicts

    def audit_corpus_tables(
        self,
        papers: list[PaperRecord],
        tables: list[ExtractedTable],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Cross-check intra-table duplicate row labels and prose-vs-table metric mismatches across all papers."""
        table_conflicts: list[dict[str, Any]] = []
        value_conflicts: list[dict[str, Any]] = []

        # 1. Intra-table duplicate first-column labels with different primary numeric cells
        for tbl in tables:
            by_label: dict[str, list[tuple[int, str, str]]] = defaultdict(list)
            for row in tbl.rows:
                if len(row.cells) < 2:
                    continue
                label = row.cells[0].strip().lower()
                if not label or _QUALIFIER_RX.search(row.raw_line):
                    continue
                val_cell = next((c for c in row.cells[1:] if _SCALAR_UNIT_RX.search(c)), "")
                if val_cell:
                    by_label[label].append((row.row_index, _numeric_signature(val_cell), val_cell))
            for label, entries in by_label.items():
                distinct_sigs = {e[1] for e in entries}
                if len(distinct_sigs) > 1:
                    table_conflicts.append({
                        "source_document_id": tbl.source_document_id,
                        "table_id": tbl.table_id,
                        "row_label": label,
                        "values": [e[2] for e in entries[:4]],
                        "row_indices": [e[0] for e in entries[:4]],
                        "detail": f"Table {tbl.table_id} lists conflicting values for row '{label}'",
                    })

        # 2. Prose primary metric vs unqualified table row value for the same document
        by_doc_tables: dict[str, list[ExtractedTable]] = defaultdict(list)
        for tbl in tables:
            by_doc_tables[tbl.source_document_id].append(tbl)

        for paper in papers:
            metric_num = paper.signals.get("metric_numeric")
            metric_unit = str(paper.signals.get("metric_unit") or "").lower()
            if metric_num is None:
                continue
            metric_sig = _numeric_signature(str(metric_num))
            doc_tables = by_doc_tables.get(paper.source_document_id, [])
            for tbl in doc_tables:
                for row in tbl.rows:
                    if _QUALIFIER_RX.search(row.raw_line):
                        continue
                    row_low = row.raw_line.lower()
                    if metric_unit and metric_unit not in row_low:
                        continue
                    if not any(k in row_low for k in ("efficiency", "removal", "conductivity", "rate", "retention", "accuracy", "f1", "resistance")):
                        continue
                    for ci, cell in enumerate(row.cells):
                        m = _SCALAR_UNIT_RX.search(cell)
                        if not m:
                            continue
                        cell_unit = (m.group(2) or "").lower()
                        if metric_unit and cell_unit and cell_unit != metric_unit:
                            continue
                        if _numeric_signature(m.group(1)) != metric_sig:
                            value_conflicts.append({
                                "source_document_id": paper.source_document_id,
                                "field_id": "evaluation_metric",
                                "text_value": paper.fields["evaluation_metric"].value,
                                "table_value": m.group(0).strip(),
                                "table_id": tbl.table_id,
                                "row_index": row.row_index,
                                "column_name": tbl.header[ci] if ci < len(tbl.header) else "",
                                "line_start": row.line_start,
                                "detail": "Prose primary metric and unqualified table cell value differ",
                            })
                            break

        return table_conflicts, value_conflicts

    @staticmethod
    def _search_prose(desc: str, expected_unit: str, paragraphs: list[ParagraphRecord]) -> list[_FieldCandidate]:
        kws = _extract_keywords(desc)
        if not kws:
            return []
        primary, secondary = kws[0], kws[1:]
        cands: list[_FieldCandidate] = []
        for para in paragraphs:
            for sent in re.split(r"(?<=[.!?;。！？；])\s+|\r?\n+", para.raw_text):
                s = sent.strip()
                if len(s) < 6 or not _text_has_stem(s, primary):
                    continue
                sec_hits = sum(1 for k in secondary if _text_has_stem(s, k))
                for clause in re.split(r",|;| and | but |，|；", s):
                    cl = clause.strip()
                    if not cl or not _text_has_stem(cl, primary):
                        continue
                    negated = bool(_NEGATION_RX.search(cl))
                    qualified = bool(_QUALIFIER_RX.search(cl))
                    val, unit = TargetFieldMatcher._pick_clause_value(cl, expected_unit)
                    stat_m = _STATISTIC_RX.search(cl)
                    cond_m = _CONDITION_RX.search(cl)
                    comp_m = _COMPARATOR_RX.search(cl)
                    cands.append(
                        _FieldCandidate(
                            source_document_id=para.source_document_id,
                            paragraph_id=para.paragraph_id,
                            quote=cl if len(cl) >= 12 else s,
                            value=val,
                            unit=unit,
                            statistic=stat_m.group(0).strip() if stat_m else "",
                            condition=cut_word_boundary(cond_m.group(0), 64) if cond_m else "",
                            comparator=cut_word_boundary(comp_m.group(0), 48) if comp_m else "",
                            score=2.0 + sec_hits + (0.6 if val else 0.0),
                            negated=negated,
                            qualified=qualified,
                        )
                    )
                    break
        return cands

    @staticmethod
    def _pick_clause_value(clause: str, expected_unit: str) -> tuple[str, str]:
        matches = list(_SCALAR_UNIT_RX.finditer(clause))
        if not matches:
            return "", ""
        if expected_unit:
            eu_low = expected_unit.lower()
            for m in matches:
                if (m.group(2) or "").lower() == eu_low:
                    return m.group(0).strip(), (m.group(2) or "").strip()
        best = matches[0]
        return best.group(0).strip(), (best.group(2) or "").strip()

    @staticmethod
    def _search_tables(desc: str, expected_unit: str, tables: list[ExtractedTable]) -> list[_FieldCandidate]:
        kws = _extract_keywords(desc)
        if not kws:
            return []
        primary, secondary = kws[0], kws[1:]
        cands: list[_FieldCandidate] = []
        for tbl in tables:
            for row in tbl.rows:
                if not row.cells:
                    continue
                sec_hits = sum(1 for k in secondary if _text_has_stem(row.raw_line, k))
                qualified = bool(_QUALIFIER_RX.search(row.raw_line))
                # Row-label match
                if _text_has_stem(row.cells[0], primary):
                    for ci in range(1, len(row.cells)):
                        val, unit = TargetFieldMatcher._pick_clause_value(row.cells[ci], expected_unit)
                        if val:
                            cands.append(
                                _FieldCandidate(
                                    source_document_id=tbl.source_document_id,
                                    paragraph_id=row.paragraph_id,
                                    quote=row.cells[ci] if len(row.cells[ci]) >= 6 else row.raw_line,
                                    value=val,
                                    unit=unit,
                                    statistic="",
                                    condition="",
                                    comparator="",
                                    score=2.2 + sec_hits,
                                    negated=bool(_NEGATION_RX.search(row.raw_line)),
                                    qualified=qualified,
                                    table_id=tbl.table_id,
                                    row_index=row.row_index,
                                    column_index=ci,
                                    column_name=tbl.header[ci] if ci < len(tbl.header) else "",
                                    line_start=row.line_start,
                                )
                            )
                            break
                # Column-header match
                for ci, col_name in enumerate(tbl.header):
                    if ci >= len(row.cells) or ci == 0:
                        continue
                    if _text_has_stem(col_name, primary):
                        val, unit = TargetFieldMatcher._pick_clause_value(row.cells[ci], expected_unit)
                        if val:
                            cands.append(
                                _FieldCandidate(
                                    source_document_id=tbl.source_document_id,
                                    paragraph_id=row.paragraph_id,
                                    quote=row.cells[ci] if len(row.cells[ci]) >= 6 else row.raw_line,
                                    value=val,
                                    unit=unit,
                                    statistic="",
                                    condition="",
                                    comparator="",
                                    score=2.0 + sec_hits,
                                    negated=bool(_NEGATION_RX.search(row.raw_line)),
                                    qualified=qualified,
                                    table_id=tbl.table_id,
                                    row_index=row.row_index,
                                    column_index=ci,
                                    column_name=col_name,
                                    line_start=row.line_start,
                                )
                            )
        return cands

    @staticmethod
    def _decide_field_record(fid: str, desc: str, cands: list[_FieldCandidate]) -> CustomFieldRecord:
        if not cands:
            return CustomFieldRecord(
                field_id=fid,
                requested=desc,
                field_status="not_reported",
                answer_status=_ANSWER_STATUS_MAP["not_reported"],
                value=None,
                note="No matching mention found in supplied corpus",
            )
        negated = [c for c in cands if c.negated]
        positive_vals = [c for c in cands if not c.negated and c.value]
        if not positive_vals:
            ref = negated[0] if negated else cands[0]
            status = "not_reported" if negated else "extraction_failed"
            note = "Explicitly stated as not reported in source text" if negated else "Field term mentioned without separable scalar value"
            return CustomFieldRecord(
                field_id=fid,
                requested=desc,
                field_status=status,
                answer_status=_ANSWER_STATUS_MAP[status],
                value=None,
                source_document_id=ref.source_document_id,
                paragraph_id=ref.paragraph_id,
                verbatim_quote=ref.quote,
                location={"paragraph_id": ref.paragraph_id, "table_id": ref.table_id, "line_start": ref.line_start},
                note=note,
            )

        # Check conflict across unqualified positive hits within same document
        unqual = [c for c in positive_vals if not c.qualified] or positive_vals
        best = unqual[0]
        same_doc_sigs = {
            _numeric_signature(c.value)
            for c in unqual
            if c.source_document_id == best.source_document_id
        }
        status = "source_conflict" if len(same_doc_sigs) > 1 else "reported"
        loc: dict[str, Any] = {"paragraph_id": best.paragraph_id}
        if best.table_id:
            loc.update({
                "table_id": best.table_id,
                "row_index": best.row_index,
                "column_index": best.column_index,
                "column_name": best.column_name,
                "line_start": best.line_start,
            })
        return CustomFieldRecord(
            field_id=fid,
            requested=desc,
            field_status=status,
            answer_status=_ANSWER_STATUS_MAP[status],
            value=best.value,
            unit=best.unit,
            statistic=best.statistic,
            condition=best.condition,
            comparator=best.comparator,
            source_document_id=best.source_document_id,
            paragraph_id=best.paragraph_id,
            verbatim_quote=best.quote,
            location=loc,
            note="Conflicting unqualified values detected within the same source" if status == "source_conflict" else "",
        )


class CoverageAndAnchorBuilder:
    """Builds truthful reading coverage, preserved factual anchors and open question inventories."""

    @staticmethod
    def build_coverage(
        manifest: list[ManifestDoc],
        paras_by_doc: dict[str, list[ParagraphRecord]],
    ) -> dict[str, Any]:
        files_read: list[str] = []
        not_read: list[dict[str, str]] = []
        sections_read: list[dict[str, Any]] = []
        total_paras = 0

        for mdoc in manifest:
            if not mdoc.readable:
                not_read.append({
                    "source_document_id": mdoc.source_document_id,
                    "filename": mdoc.filename,
                    "reason": mdoc.issue or "unreadable_or_missing",
                })
                continue
            files_read.append(mdoc.filename)
            paras = paras_by_doc.get(mdoc.source_document_id, [])
            total_paras += len(paras)
            headings: list[str] = []
            for p in paras:
                first_ln = (p.raw_text.splitlines() or [""])[0].strip()
                if first_ln and len(first_ln) <= 120 and _HEADING_RX.match(first_ln):
                    headings.append(first_ln)
            if headings:
                for hd in headings[:16]:
                    sections_read.append({"source_document_id": mdoc.source_document_id, "section": hd, "read": True})
            else:
                sections_read.append({
                    "source_document_id": mdoc.source_document_id,
                    "section": "(whole document without explicit headings)",
                    "paragraphs": len(paras),
                    "read": True,
                })

        return {
            "files_read": files_read,
            "paragraphs_read": total_paras,
            "sections_read": sections_read,
            "not_read": not_read,
        }

    @staticmethod
    def extract_preserved_anchors(paragraphs: list[ParagraphRecord], cap: int = 36) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        detectors: tuple[tuple[str, re.Pattern[str]], ...] = (
            ("units", _PRESERVE_UNIT_RX),
            ("figures", _PRESERVE_FIG_RX),
            ("citations", _PRESERVE_CITE_RX),
            ("numbers", _PRESERVE_NUM_RX),
        )
        for para in paragraphs:
            for kind, rx in detectors:
                for match in rx.finditer(para.raw_text):
                    val = match.group(0).strip()
                    sig = (kind, val)
                    if sig in seen:
                        continue
                    seen.add(sig)
                    out.append({
                        "fact_id": f"F{len(out) + 1:03d}",
                        "kind": kind,
                        "value": val,
                        "source_document_id": para.source_document_id,
                        "paragraph_id": para.paragraph_id,
                        "verbatim_quote": cut_raw_prefix_word_boundary(para.raw_text, 180),
                    })
                    if len(out) >= cap:
                        return out
        return out

    @staticmethod
    def extract_open_questions(task_text: str, instruction: str, workorder_question: str, cap: int = 12) -> list[str]:
        blob = "\n".join(part for part in (workorder_question, instruction, task_text) if part)
        questions: list[str] = []
        seen: set[str] = set()
        for sent in re.split(r"(?<=[.!?。！？])\s+|\r?\n+", blob):
            s = sent.strip().lstrip("-*# ")
            if not s or len(s) < 6 or len(s) > 280:
                continue
            is_q = s.endswith(("?", "？")) or bool(
                re.match(r"^(?:can|could|do|does|are|is|how|why|what|which|whether|是否|能否|如何|为何|哪些|多少)", s, re.I)
            )
            if is_q and s.lower() not in seen:
                seen.add(s.lower())
                questions.append(s)
                if len(questions) >= cap:
                    break
        return questions


class ResultSelfChecker:
    """Independent structural self-check invoked prior to final serialization."""

    @staticmethod
    def check(
        result_obj: dict[str, Any],
        contract_specs: list[ContractFieldSpec],
        bundle: SynthesisBundle,
    ) -> list[str]:
        defects: list[str] = []
        for spec in contract_specs:
            if spec.key not in result_obj:
                defects.append(f"declared contract key '{spec.key}' missing from result.json")
            elif result_obj.get(spec.key) is None:
                defects.append(f"declared contract key '{spec.key}' is null")
        if not str(result_obj.get("case_id") or "").strip():
            defects.append("case_id is empty")
        status_str = str(result_obj.get("status") or "")
        if status_str not in VALID_STATUS_STRINGS:
            defects.append(f"status '{status_str}' outside contract vocabulary")
        if status_str == RunStatus.ANSWERED.value and bundle.papers:
            ev = result_obj.get("evidence")
            if isinstance(ev, list) and not ev:
                defects.append("status is 'answered' with readable papers but evidence list is empty")
        claims = result_obj.get("claims")
        if isinstance(claims, list):
            for idx, item in enumerate(claims):
                if isinstance(item, dict) and not item.get("evidence"):
                    defects.append(f"claims[{idx}] carries no evidence anchor")
                    break
        return defects
