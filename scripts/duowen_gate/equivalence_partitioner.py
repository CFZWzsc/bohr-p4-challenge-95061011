"""Eight-axis comparability equivalence partitioner and Stage-1 dossier writer."""

from __future__ import annotations

import csv
import itertools
import json
import re
from pathlib import Path
from typing import Any

from .corpus_harvester import squash_space
from .protocol_types import (
    ALL_EQUIVALENCE_AXES,
    ANALYTE_RULES,
    COMMON_FIELD_KEYS,
    CORE_V2_AXES,
    DATASET_RULES,
    DOSSIER_UTF8_CAP,
    EXTENDED_V2_AXES,
    MATERIAL_SCAFFOLD_RULES,
    METRIC_UNIT_RULES,
    NEGATION_OR_OMISSION_RX,
    PROTOCOL_RULES,
    TASK_RULES,
    AnchorSpan,
    DocumentSheet,
    FieldSlot,
    PairRelation,
    RegexTagRule,
    ReportingFlag,
)


def clip_verbatim(raw_text: str, ceiling: int = 160) -> str:
    """Return an exact contiguous substring of `raw_text` without appending ellipses."""
    clean = squash_space(raw_text)
    if len(clean) <= ceiling:
        return clean
    prefix = clean[:ceiling]
    boundary = prefix.rfind(" ")
    return prefix[:boundary].strip() if boundary > (ceiling // 2) else prefix.strip()


def _scan_tag_rules(
    spans: tuple[AnchorSpan, ...],
    rules: tuple[RegexTagRule, ...],
    skip_when_negated: bool = False,
) -> tuple[RegexTagRule | None, AnchorSpan | None]:
    for rule in rules:
        for sp in spans:
            hit = rule.matcher.search(sp.verbatim_text)
            if not hit:
                continue
            if skip_when_negated:
                window = sp.verbatim_text[max(0, hit.start() - 16) : min(len(sp.verbatim_text), hit.end() + 48)]
                if NEGATION_OR_OMISSION_RX.search(window):
                    continue
            return rule, sp
    return None, None


def _harvest_budget_tokens(spans: tuple[AnchorSpan, ...]) -> tuple[dict[str, str], AnchorSpan | None]:
    kv: dict[str, str] = {}
    anchor_ref: AnchorSpan | None = None

    def register(key: str, val: str, sp: AnchorSpan) -> None:
        nonlocal anchor_ref
        if key not in kv:
            kv[key] = val
            if anchor_ref is None:
                anchor_ref = sp

    for sp in spans:
        txt = sp.verbatim_text
        # Applied potential (V vs RHE / Ag/AgCl)
        m_pot = re.search(r"([+-]?\d+(?:\.\d+)?)\s*V\s*(?:vs\.?\s*(?:RHE|Ag/AgCl|SCE))?", txt, re.IGNORECASE)
        if m_pot and ("rhe" in m_pot.group(0).lower() or "potential" in txt.lower() or "electroly" in txt.lower()):
            register("potential", f"{m_pot.group(1)} V", sp)

        # Catalyst loading / dosage (check explicit omission first!)
        if re.search(r"(?:mass\s+loading|catalyst\s+(?:mass\s+)?(?:loading|dosage)|dosage).{0,42}?(?:not\s+reported|unreported|omitted|未报告|未披露)", txt, re.IGNORECASE):
            register("loading_or_dosage", ReportingFlag.NOT_REPORTED.value, sp)
        else:
            m_load = re.search(
                r"\b(\d+(?:\.\d+)?)\s*(mg\s*cm\^-2|mg/cm2|g/L|g\s*L\^-1|mg/L\s+catalyst)\b",
                txt,
                re.IGNORECASE,
            )
            if m_load:
                unit_norm = re.sub(r"\s+", " ", m_load.group(2))
                register("loading_or_dosage", f"{m_load.group(1)} {unit_norm}", sp)

        # Reaction / test duration (avoid cycle-stability sentence false hits)
        for m_dur in re.finditer(r"\b(\d+(?:\.\d+)?)\s*(min|minutes?|h|hours?|epochs?)\b", txt, re.IGNORECASE):
            vicinity = txt[max(0, m_dur.start() - 24) : min(len(txt), m_dur.end() + 24)].lower()
            if any(skip_w in vicinity for skip_w in ("consecutive", "cycles", "after 5", "after 3", "resistance")):
                continue
            u_raw = m_dur.group(2).lower()
            u_std = "min" if u_raw.startswith("min") else ("h" if u_raw.startswith("h") else u_raw)
            register("duration", f"{m_dur.group(1)} {u_std}", sp)
            break

        # Initial reactant / pollutant concentration
        for m_conc in re.finditer(r"\b(\d+(?:\.\d+)?)\s*(mg/L|ppm|mM|uM|μM)\b", txt, re.IGNORECASE):
            tail = txt[m_conc.start() : min(len(txt), m_conc.end() + 28)].lower()
            head = txt[max(0, m_conc.start() - 28) : m_conc.start()].lower()
            if any(bad in head or bad in tail for bad in ("leaching", "dissolved", "toc", "hardness", "na2so4", "tds", "cl-")):
                continue
            register("initial_conc", f"{m_conc.group(1)} {m_conc.group(2)}", sp)
            break

        # Light source or chemical oxidant budget
        m_aux = re.search(
            r"\b(UV-?A|UV-?C|visible\s+Xe\s+lamp|simulated\s+sunlight|\d+(?:\.\d+)?\s*mM\s*(?:PMS|PDS|H2O2))\b",
            txt,
            re.IGNORECASE,
        )
        if m_aux:
            register("energy_or_oxidant", squash_space(m_aux.group(1)), sp)

    return kv, anchor_ref


class EquivalencePartitioner:
    """Profiles isolated documents, runs pairwise 8-axis equivalence checks, and emits Stage-1 artifacts."""

    @classmethod
    def analyze_bundle(cls, bundle: dict[str, Any]) -> dict[str, Any]:
        sheets: tuple[DocumentSheet, ...] = tuple(bundle.get("documents") or ())
        wo_obj: dict[str, Any] = bundle.get("workorder_obj") or {}
        dup_groups: list[dict[str, Any]] = list(bundle.get("duplicate_groups") or [])
        dup_secondary_ids = {str(g.get("duplicate_document_id")) for g in dup_groups if g.get("duplicate_document_id")}

        profiles = [cls._profile_one_sheet(sh, sh.source_document_id in dup_secondary_ids) for sh in sheets]
        usable_independent = [p for p in profiles if p["readable"] and not p["is_duplicate_copy"]]

        active_axes = cls._select_active_axes(wo_obj, usable_independent)
        pairwise_ledger = [
            cls._evaluate_pair(pa, pb, active_axes)
            for pa, pb in itertools.combinations(usable_independent, 2)
        ]

        cliques = cls._maximal_comparable_cliques(
            [p["source_document_id"] for p in usable_independent],
            pairwise_ledger,
        )
        by_id = {p["source_document_id"]: p for p in profiles}

        comparable_subsets: list[dict[str, Any]] = []
        grouped_ids: set[str] = set()
        for idx, members in enumerate(cliques, start=1):
            grouped_ids.update(members)
            rep = by_id[members[0]]
            shared = {
                ax: rep["axes"][ax]
                for ax in active_axes
                if ax != "material" and rep["axes"].get(ax) != ReportingFlag.NOT_REPORTED.value
            }
            mat_variants = sorted({by_id[m]["axes"]["material"] for m in members})
            mode = "homogeneous_replicate_subset" if len(mat_variants) == 1 else "controlled_variable_benchmark_subset"
            comparable_subsets.append(
                {
                    "subset_id": f"SUBGROUP-{idx:02d}",
                    "document_ids": members,
                    "comparison_mode": mode,
                    "shared_axes": shared,
                    "material_scaffold": rep["material_scaffold"],
                    "evaluated_variants": mat_variants,
                    "pooling_policy": (
                        "允许在相同基准协议与单位下做受控定量差值(Δ)与区间对照；不同催化剂/改性变体仍保留独立原值，不做盲目算术平均。"
                    ),
                }
            )

        noncomparable_studies: list[dict[str, Any]] = []
        for prof in usable_independent:
            did = prof["source_document_id"]
            if did in grouped_ids:
                continue
            incident = [pw for pw in pairwise_ledger if did in pw["pair"] and pw["verdict"] != PairRelation.COMPARABLE.value]
            axes_hit = sorted({ax for pw in incident for ax in pw["mismatched_axes"]})
            reasons = [pw["refusal_reason"] for pw in incident if pw["refusal_reason"]]
            verdict_tag = (
                PairRelation.NONCOMPARABLE.value
                if any(pw["verdict"] == PairRelation.NONCOMPARABLE.value for pw in incident)
                else PairRelation.NEEDS_CONFIRMATION.value
            )
            ev_list = [
                {
                    "source_document_id": did,
                    "paragraph_id": prof["fields"][fk]["paragraph_id"],
                    "field": fk,
                    "quote": prof["fields"][fk]["quote"],
                }
                for fk in ("target_or_dataset", "method_protocol", "conditions_budget", "metric_units")
                if prof["fields"][fk]["quote"] and prof["fields"][fk]["paragraph_id"] != "NONE"
            ]
            noncomparable_studies.append(
                {
                    "source_document_id": did,
                    "filename": prof["filename"],
                    "verdict": verdict_tag,
                    "pooling_refused": True,
                    "mismatched_axes": axes_hit,
                    "refusal_justification": (
                        reasons[0]
                        if reasons
                        else f"{did} 与批内其余文献存在关键实验条件或量纲异质性，严禁合并池化并予以独立保留。"
                    ),
                    "evidence": ev_list[:3],
                }
            )

        unreported_ledger = [item for prof in profiles for item in prof["unreported_items"]]
        anomalies = [
            {
                "source_document_id": sh.source_document_id,
                "filename": sh.filename,
                "parse_status": sh.parse_state,
                "detail": sh.parse_detail or "文档无法解析或无有效正文",
            }
            for sh in sheets
            if not sh.is_usable
        ]

        usable_cnt = len(usable_independent)
        in_errs = list(bundle.get("input_errors") or [])
        if in_errs and len(sheets) == 0:
            rec_status = "input_error"
            rec_reason = f"输入目录或契约文件读取异常: {'; '.join(in_errs[:3])}"
        elif usable_cnt < 2:
            rec_status = "insufficient_evidence"
            rec_reason = f"独立可读论文仅 {usable_cnt} 篇（少于多文档对照最低要求 2 篇），严禁以单篇总结替代跨文比较。"
        elif anomalies:
            rec_status = "partial"
            rec_reason = f"已完成 {usable_cnt} 篇可读文献的等价门控对比，但有 {len(anomalies)} 份文件解析失败或缺失。"
        else:
            rec_status = "answered"
            rec_reason = f"全部 {usable_cnt} 篇可读文献均已完成七组共同字段抽取与八轴等价性前置检定。"

        question_text = str(
            wo_obj.get("research_question")
            or wo_obj.get("question")
            or (bundle.get("case_obj") or {}).get("task_instruction")
            or bundle.get("task_text")
            or ""
        ).strip()

        return {
            "case_id": bundle["case_id"],
            "workorder_path": bundle["workorder_path"],
            "research_question": question_text[:1200],
            "active_axes": active_axes,
            "documents_total": len(sheets),
            "readable_documents_count": usable_cnt,
            "multi_document_satisfied": usable_cnt >= 2,
            "recommended_status": rec_status,
            "status_reason": rec_reason,
            "output_contract": bundle["output_contract"],
            "profiles": profiles,
            "pairwise_comparability": pairwise_ledger,
            "comparable_subsets": comparable_subsets,
            "noncomparable_studies": noncomparable_studies,
            "unreported_fields": unreported_ledger,
            "duplicate_documents": dup_groups,
            "parse_anomalies": anomalies,
            "input_errors": in_errs,
            "known_identifiers": bundle["known_identifiers"],
        }

    @staticmethod
    def _select_active_axes(wo_obj: dict[str, Any], usable_profiles: list[dict[str, Any]]) -> list[str]:
        axes = list(CORE_V2_AXES)
        declared = wo_obj.get("comparability_axes") or wo_obj.get("axes")
        if isinstance(declared, list):
            for item in declared:
                key = str(item).strip().lower()
                if key in ALL_EQUIVALENCE_AXES and key not in axes:
                    axes.append(key)
        for ext_ax in EXTENDED_V2_AXES:
            if ext_ax not in axes and any(p["axes"].get(ext_ax) != ReportingFlag.NOT_REPORTED.value for p in usable_profiles):
                axes.append(ext_ax)
        return axes

    @classmethod
    def _profile_one_sheet(cls, sh: DocumentSheet, is_dup_copy: bool) -> dict[str, Any]:
        nr = ReportingFlag.NOT_REPORTED.value
        did = sh.source_document_id
        if not sh.is_usable:
            blank_fields = {
                fk: FieldSlot(nr, "", nr, did, "NONE", "").as_mapping()
                for fk in COMMON_FIELD_KEYS
            }
            return {
                "source_document_id": did,
                "filename": sh.filename,
                "parse_status": sh.parse_state,
                "readable": False,
                "is_duplicate_copy": is_dup_copy,
                "axes": {ax: nr for ax in ALL_EQUIVALENCE_AXES},
                "material_scaffold": nr,
                "unit_family": nr,
                "budget_kv": {},
                "primary_metric_figure": nr,
                "fields": blank_fields,
                "unreported_items": [
                    {
                        "source_document_id": did,
                        "paragraph_id": "NONE",
                        "field": "full_document",
                        "reporting_state": nr,
                        "detail": sh.parse_detail or f"parse_status={sh.parse_state}",
                        "quote": "",
                    }
                ],
                "representative_spans": [],
            }

        spans = sh.spans
        task_rule, task_sp = _scan_tag_rules(spans, TASK_RULES)
        analyte_rule, analyte_sp = _scan_tag_rules(spans, ANALYTE_RULES)
        dataset_rule, dataset_sp = _scan_tag_rules(spans, DATASET_RULES)
        proto_rule, proto_sp = _scan_tag_rules(spans, PROTOCOL_RULES)
        scaf_rule, scaf_sp = _scan_tag_rules(spans, MATERIAL_SCAFFOLD_RULES)
        met_rule, met_sp = _scan_tag_rules(spans, METRIC_UNIT_RULES, skip_when_negated=True)
        budget_kv, budget_sp = _harvest_budget_tokens(spans)

        # Refine specific material variant label (e.g. Pd-Cu2O/CF vs Cu2O/CF vs Fe-N-C)
        scaffold_tag = scaf_rule.canonical_tag if scaf_rule else nr
        variant_label = cls._extract_specific_material(spans, scaffold_tag)
        mat_anchor = scaf_sp or (spans[0] if spans else None)

        # Extract headline quantitative figure around metric match
        metric_figure = cls._extract_metric_figure(met_sp, met_rule)

        budget_summary = (
            "; ".join(f"{k}={v}" for k, v in sorted(budget_kv.items()))
            if budget_kv
            else nr
        )

        wo_hints = sh.workorder_meta.get("comparability_axes") if isinstance(sh.workorder_meta.get("comparability_axes"), dict) else {}
        unit_tag = f"{met_rule.family_group}:{met_rule.unit_symbol}" if met_rule else nr
        axes_map = {
            "task": str(wo_hints.get("task") or (task_rule.canonical_tag if task_rule else nr)),
            "metric": str(wo_hints.get("metric") or (met_rule.canonical_tag if met_rule else nr)),
            "units": str(wo_hints.get("units") or unit_tag),
            "material": str(wo_hints.get("material") or variant_label),
            "pollutant": str(wo_hints.get("pollutant") or (analyte_rule.canonical_tag if analyte_rule else nr)),
            "budget": str(wo_hints.get("budget") or budget_summary),
            "dataset": str(wo_hints.get("dataset") or (dataset_rule.canonical_tag if dataset_rule else nr)),
            "protocol": str(wo_hints.get("protocol") or (proto_rule.canonical_tag if proto_rule else nr)),
        }

        # Sample replicates & baseline control span
        rep_sp = next(
            (
                sp
                for sp in spans
                if re.search(
                    r"\b(?:n\s*=\s*\d+|across\s+\d+\s+(?:independent|replicate|flow|batches|runs|patients)|random\s+split|temporal\s+split|\d+-fold)\b",
                    sp.verbatim_text,
                    re.IGNORECASE,
                )
            ),
            None,
        )
        rep_summary = cls._extract_sample_summary(rep_sp, axes_map["protocol"])

        # Finding & limitation spans
        find_sp = met_sp or next(
            (
                sp
                for sp in spans
                if re.search(r"\b(?:achieved|delivered|yielded|reached|outperformed|improved)\b|达到|实现|优于", sp.verbatim_text, re.IGNORECASE)
            ),
            None,
        )
        lim_sp = next(
            (
                sp
                for sp in spans
                if "limitation" in sp.section_title.lower()
                or re.search(r"\b(?:leaching|fouling|scaling|limitations?|cost|drop|omitted|not\s+evaluated)\b|局限|溶出|结垢|污染", sp.verbatim_text, re.IGNORECASE)
            ),
            None,
        )
        finding_val = cls._compose_finding_summary(find_sp, lim_sp)
        finding_anchor = find_sp or lim_sp

        # Explicit unreported disclosures in text
        unreported_items: list[dict[str, Any]] = []
        for sp in spans:
            if NEGATION_OR_OMISSION_RX.search(sp.verbatim_text):
                field_guess = cls._classify_omitted_field(sp.verbatim_text)
                unreported_items.append(
                    {
                        "source_document_id": did,
                        "paragraph_id": sp.paragraph_id,
                        "field": field_guess,
                        "reporting_state": nr,
                        "quote": clip_verbatim(sp.verbatim_text, 160),
                    }
                )

        def build_slot(val_str: str, unit_str: str, sp_obj: AnchorSpan | None) -> dict[str, Any]:
            if not val_str or val_str == nr or sp_obj is None:
                return FieldSlot(
                    value=nr,
                    unit=unit_str,
                    reporting_state=nr,
                    source_document_id=did,
                    paragraph_id=sp_obj.paragraph_id if sp_obj else "NONE",
                    quote=clip_verbatim(sp_obj.verbatim_text, 155) if sp_obj else "",
                ).as_mapping()
            return FieldSlot(
                value=val_str,
                unit=unit_str,
                reporting_state=ReportingFlag.REPORTED.value,
                source_document_id=did,
                paragraph_id=sp_obj.paragraph_id,
                quote=clip_verbatim(sp_obj.verbatim_text, 155),
            ).as_mapping()

        target_parts = [x for x in (axes_map["dataset"], axes_map["pollutant"]) if x != nr]
        target_anchor = dataset_sp or analyte_sp
        method_parts = [x for x in (axes_map["task"], axes_map["protocol"]) if x != nr]
        method_anchor = proto_sp or task_sp

        fields_map = {
            "study_object": build_slot(variant_label, "", mat_anchor),
            "target_or_dataset": build_slot(" | ".join(target_parts) if target_parts else nr, "", target_anchor),
            "sample_and_split": build_slot(rep_summary, "", rep_sp or proto_sp),
            "method_protocol": build_slot(" / ".join(method_parts) if method_parts else nr, "", method_anchor),
            "conditions_budget": build_slot(budget_summary, "", budget_sp),
            "metric_units": build_slot(
                metric_figure if metric_figure != nr else axes_map["metric"],
                met_rule.unit_symbol if met_rule else "",
                met_sp,
            ),
            "finding_limitations": build_slot(
                finding_val,
                met_rule.unit_symbol if met_rule else "",
                finding_anchor,
            ),
        }

        rep_spans = [
            {
                "paragraph_id": sp.paragraph_id,
                "section": sp.section_title,
                "quote": clip_verbatim(sp.verbatim_text, 195),
            }
            for sp in spans
            if sp.span_kind != "heading"
        ][:8]

        return {
            "source_document_id": did,
            "filename": sh.filename,
            "parse_status": sh.parse_state,
            "readable": True,
            "is_duplicate_copy": is_dup_copy,
            "axes": axes_map,
            "material_scaffold": scaffold_tag,
            "unit_family": met_rule.family_group if met_rule else nr,
            "budget_kv": budget_kv,
            "primary_metric_figure": metric_figure,
            "fields": fields_map,
            "unreported_items": unreported_items,
            "representative_spans": rep_spans,
        }

    @staticmethod
    def _extract_specific_material(spans: tuple[AnchorSpan, ...], scaffold_tag: str) -> str:
        blocked_acronyms = {
            "NO3", "NO2", "NH3", "MB", "RHB", "MO", "SMX", "CIP", "TC", "BPA",
            "PMS", "PDS", "RHE", "SD", "TOC", "TDS", "ICP-OES", "NMR",
        }
        joined = " ".join(sp.verbatim_text for sp in spans[:5])
        # Check explicit doped / modified formulas first
        m_mod = re.search(
            r"\b(\d+(?:\.\d+)?\s*(?:at%|wt%|mol%)\s+[A-Za-z0-9\-]+(?:\s+[A-Za-z0-9\-/]+){0,5}\s*\([A-Za-z0-9,\-/]{3,16}\))",
            joined,
        )
        if m_mod:
            return squash_space(m_mod.group(1))[:68]
        for match in re.finditer(r"\(([A-Za-z0-9,\-/]{3,18})\)", joined):
            token = match.group(1).strip()
            if token.upper() in blocked_acronyms or token.isdigit():
                continue
            if any(ch.isalpha() for ch in token) and (any(ch.isdigit() for ch in token) or "-" in token or "/" in token):
                return f"{token} [{scaffold_tag}]" if scaffold_tag != ReportingFlag.NOT_REPORTED.value else token
        return scaffold_tag

    @staticmethod
    def _extract_metric_figure(sp: AnchorSpan | None, rule: RegexTagRule | None) -> str:
        nr = ReportingFlag.NOT_REPORTED.value
        if sp is None or rule is None:
            return nr
        hit = rule.matcher.search(sp.verbatim_text)
        if not hit:
            return rule.canonical_tag
        snippet = sp.verbatim_text[hit.start() : min(len(sp.verbatim_text), hit.end() + 26)]
        m_val = re.search(
            r"(\d+(?:\.\d+)?(?:\s*%\s*(?:±|\+/-)\s*\d+(?:\.\d+)?\s*%|\s*(?:±|\+/-)\s*\d+(?:\.\d+)?|\s*%|\s*(?:ug|μg|µg)\s*h\^-1\s*mg_?cat\^-1|\s*min\^-1|\s*mg/g)?)",
            snippet,
        )
        if m_val:
            return f"{rule.canonical_tag}: {squash_space(m_val.group(1))}"
        return rule.canonical_tag

    @staticmethod
    def _extract_sample_summary(sp: AnchorSpan | None, proto_val: str) -> str:
        nr = ReportingFlag.NOT_REPORTED.value
        if sp is None:
            return proto_val if proto_val != nr else nr
        m_rep = re.search(r"\b(n\s*=\s*\d+(?:\s+[A-Za-z]+){0,3})", sp.verbatim_text, re.IGNORECASE)
        if m_rep:
            base = squash_space(m_rep.group(1))
            return f"{base} ({proto_val})" if proto_val != nr else base
        return clip_verbatim(sp.verbatim_text, 96)

    @staticmethod
    def _compose_finding_summary(find_sp: AnchorSpan | None, lim_sp: AnchorSpan | None) -> str:
        parts: list[str] = []
        if find_sp is not None:
            parts.append(clip_verbatim(find_sp.verbatim_text, 115))
        if lim_sp is not None and lim_sp is not find_sp:
            parts.append("Limitation: " + clip_verbatim(lim_sp.verbatim_text, 95))
        return " | ".join(parts) if parts else ReportingFlag.NOT_REPORTED.value

    @staticmethod
    def _classify_omitted_field(sentence: str) -> str:
        low = sentence.lower()
        if "loading" in low or "dosage" in low:
            return "catalyst_mass_loading_or_dosage"
        if "faradaic efficiency" in low:
            return "faradaic_efficiency_pct"
        if "industrial wastewater" in low or "real" in low:
            return "real_wastewater_matrix_validation"
        if "percent" in low or "removal" in low:
            return "percentage_removal_metric"
        return "unreported_condition_or_metric"

    @staticmethod
    def _evaluate_pair(pa: dict[str, Any], pb: dict[str, Any], active_axes: list[str]) -> dict[str, Any]:
        nr = ReportingFlag.NOT_REPORTED.value
        hard_clashes: list[dict[str, Any]] = []
        missing_core: list[str] = []
        controlled_deltas: list[str] = []

        for ax in active_axes:
            va = pa["axes"].get(ax, nr)
            vb = pb["axes"].get(ax, nr)
            if va == nr and vb == nr:
                continue
            if va == nr or vb == nr:
                if ax in {"task", "metric", "units", "pollutant", "budget", "dataset", "protocol"}:
                    missing_core.append(ax)
                continue

            if ax == "material":
                if va == vb:
                    continue
                scaf_a, scaf_b = pa["material_scaffold"], pb["material_scaffold"]
                if scaf_a != nr and scaf_a == scaf_b:
                    controlled_deltas.append(f"共享材料基底骨架 {scaf_a}（受控改性对比: {va} vs {vb}）")
                    continue
                hard_clashes.append({"axis": "material", "doc_a": va, "doc_b": vb, "reason": "heterogeneous_material_scaffold"})
            elif ax == "units":
                if pa["unit_family"] != pb["unit_family"] or va != vb:
                    hard_clashes.append({"axis": "units", "doc_a": va, "doc_b": vb, "reason": "incompatible_unit_dimension"})
            elif ax == "budget":
                kv_a, kv_b = pa["budget_kv"], pb["budget_kv"]
                all_k = sorted(set(kv_a) | set(kv_b))
                param_clashes: list[str] = []
                param_missing: list[str] = []
                for k in all_k:
                    ka, kb = kv_a.get(k, nr), kv_b.get(k, nr)
                    if ka == kb:
                        continue
                    if ka == nr or kb == nr:
                        param_missing.append(f"{k}({ka} vs {kb})")
                    else:
                        param_clashes.append(f"{k}({ka} vs {kb})")
                if param_clashes:
                    hard_clashes.append({"axis": "budget", "doc_a": va, "doc_b": vb, "reason": "; ".join(param_clashes)})
                elif param_missing:
                    missing_core.append("budget")
            else:
                if va.lower() != vb.lower():
                    hard_clashes.append({"axis": ax, "doc_a": va, "doc_b": vb, "reason": f"{ax}_heterogeneity"})

        id_a, id_b = pa["source_document_id"], pb["source_document_id"]
        if hard_clashes:
            verdict = PairRelation.NONCOMPARABLE.value
            clash_axes = [c["axis"] for c in hard_clashes]
            detail_str = "；".join(f"{c['axis']}: {c['doc_a']} vs {c['doc_b']}" for c in hard_clashes[:4])
            refusal = f"禁止池化 {id_a} 与 {id_b}：在 {', '.join(clash_axes)} 轴存在异质冲突（{detail_str}）。"
        elif missing_core:
            verdict = PairRelation.NEEDS_CONFIRMATION.value
            clash_axes = sorted(set(missing_core))
            refusal = f"暂停合并 {id_a} 与 {id_b}：核心维度 {', '.join(clash_axes)} 存在未报告项（not_reported），严禁默认等价或补零。"
        else:
            verdict = PairRelation.COMPARABLE.value
            clash_axes = []
            refusal = ""

        return {
            "pair": [id_a, id_b],
            "verdict": verdict,
            "pooling_allowed": verdict == PairRelation.COMPARABLE.value,
            "mismatched_axes": clash_axes,
            "clash_details": hard_clashes,
            "controlled_variable_notes": controlled_deltas,
            "refusal_reason": refusal,
        }

    @staticmethod
    def _maximal_comparable_cliques(doc_ids: list[str], pairwise: list[dict[str, Any]]) -> list[list[str]]:
        adj: dict[str, set[str]] = {d: set() for d in doc_ids}
        for pw in pairwise:
            if pw["verdict"] == PairRelation.COMPARABLE.value:
                u, v = pw["pair"]
                adj[u].add(v)
                adj[v].add(u)

        cliques: list[list[str]] = []

        def bron_kerbosch(r_set: set[str], p_set: set[str], x_set: set[str]) -> None:
            if not p_set and not x_set:
                if len(r_set) >= 2:
                    ordered = [d for d in doc_ids if d in r_set]
                    if ordered not in cliques:
                        cliques.append(ordered)
                return
            for node in sorted(p_set):
                bron_kerbosch(r_set | {node}, p_set & adj[node], x_set & adj[node])
                p_set.remove(node)
                x_set.add(node)

        bron_kerbosch(set(), set(doc_ids), set())
        cliques.sort(key=lambda c: (-len(c), c[0]))
        return cliques

    @classmethod
    def emit_stage1_files(
        cls,
        bundle: dict[str, Any],
        analysis: dict[str, Any],
        work_dir: Path,
        out_dir: Path,
    ) -> dict[str, Any]:
        work_dir.mkdir(parents=True, exist_ok=True)
        out_dir.mkdir(parents=True, exist_ok=True)

        sheets: tuple[DocumentSheet, ...] = tuple(bundle.get("documents") or ())
        state_obj = {
            "analysis": analysis,
            "raw_output_contract": bundle.get("raw_output_contract"),
            "documents_index": [sh.as_mapping() for sh in sheets],
        }
        (work_dir / "precheck_state.json").write_text(
            json.dumps(state_obj, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        # Full indexed paragraph ledger
        para_lines: list[str] = []
        for sh in sheets:
            para_lines.append(
                f"=== {sh.source_document_id} | file={sh.filename} | status={sh.parse_state} | pages={sh.page_total} ==="
            )
            if not sh.spans:
                para_lines.append(f"[{sh.source_document_id} | NONE] {sh.parse_detail or 'no_readable_text'}")
            for sp in sh.spans:
                para_lines.append(
                    f"[{sh.source_document_id} | {sp.paragraph_id} | p.{sp.page_no} | {sp.section_title}] {sp.verbatim_text}"
                )
            para_lines.append("")
        (work_dir / "indexed_paragraphs.txt").write_text("\n".join(para_lines), encoding="utf-8")

        # Companion deliverables in /app/output
        cls._write_companion_csv(analysis, out_dir / "comparison-matrix.csv")
        cls._write_companion_audit(analysis, out_dir / "comparability-audit.json")
        cls._write_companion_cards(analysis, out_dir / "evidence-cards.json")
        cls._write_anomaly_ledger(analysis, out_dir / "anomaly-report.json")

        dossier_text = cls._compose_dossier_markdown(analysis)
        dossier_path = work_dir / "precheck_dossier.md"
        dossier_path.write_text(dossier_text, encoding="utf-8")

        return {
            "ok": True,
            "case_id": analysis["case_id"],
            "recommended_status": analysis["recommended_status"],
            "documents_total": analysis["documents_total"],
            "readable_documents_count": analysis["readable_documents_count"],
            "comparable_subsets": [s["document_ids"] for s in analysis["comparable_subsets"]],
            "noncomparable_study_ids": [n["source_document_id"] for n in analysis["noncomparable_studies"]],
            "unreported_count": len(analysis["unreported_fields"]),
            "dossier_path": str(dossier_path),
            "dossier_bytes": len(dossier_text.encode("utf-8")),
            "next_action": "Read /app/work/precheck_dossier.md and /input/case.json, write /app/output/synthesis-report.md, write /app/output/result.json, then run finalize --autofix.",
        }

    @staticmethod
    def _write_companion_csv(analysis: dict[str, Any], target: Path) -> None:
        group_of: dict[str, str] = {}
        for sub in analysis["comparable_subsets"]:
            for did in sub["document_ids"]:
                group_of[did] = sub["subset_id"]
        for nc in analysis["noncomparable_studies"]:
            group_of[nc["source_document_id"]] = f"NONCOMPARABLE({nc['verdict']})"

        with target.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                [
                    "source_document_id",
                    "filename",
                    "comparability_partition",
                    "common_field",
                    "value",
                    "unit",
                    "reporting_state",
                    "paragraph_id",
                    "quote",
                ]
            )
            for prof in analysis["profiles"]:
                did = prof["source_document_id"]
                part = group_of.get(did, "UNREADABLE" if not prof["readable"] else "ISOLATED")
                for fk in COMMON_FIELD_KEYS:
                    slot = prof["fields"][fk]
                    writer.writerow(
                        [
                            did,
                            prof["filename"],
                            part,
                            fk,
                            slot["value"],
                            slot["unit"],
                            slot["reporting_state"],
                            slot["paragraph_id"],
                            slot["quote"],
                        ]
                    )

    @staticmethod
    def _write_companion_audit(analysis: dict[str, Any], target: Path) -> None:
        payload = {
            "case_id": analysis["case_id"],
            "workorder_path": analysis["workorder_path"],
            "active_axes": analysis["active_axes"],
            "documents_total": analysis["documents_total"],
            "readable_documents_count": analysis["readable_documents_count"],
            "multi_document_satisfied": analysis["multi_document_satisfied"],
            "comparable_subsets": analysis["comparable_subsets"],
            "noncomparable_studies": analysis["noncomparable_studies"],
            "pairwise_comparability": analysis["pairwise_comparability"],
            "unreported_fields": analysis["unreported_fields"],
            "duplicate_documents": analysis["duplicate_documents"],
            "parse_anomalies": analysis["parse_anomalies"],
        }
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    @staticmethod
    def _write_companion_cards(analysis: dict[str, Any], target: Path) -> None:
        group_of = {
            did: sub["subset_id"]
            for sub in analysis["comparable_subsets"]
            for did in sub["document_ids"]
        }
        cards: list[dict[str, Any]] = []
        for idx, prof in enumerate(analysis["profiles"], start=1):
            if not prof["readable"]:
                continue
            did = prof["source_document_id"]
            mu = prof["fields"]["metric_units"]
            fl = prof["fields"]["finding_limitations"]
            cards.append(
                {
                    "card_id": f"CARD-{idx:02d}",
                    "source_document_id": did,
                    "filename": prof["filename"],
                    "comparability_group": group_of.get(did, "NONCOMPARABLE_ISOLATED"),
                    "axes": prof["axes"],
                    "headline_metric": {
                        "value": mu["value"],
                        "unit": mu["unit"],
                        "reporting_state": mu["reporting_state"],
                        "paragraph_id": mu["paragraph_id"],
                        "quote": mu["quote"],
                    },
                    "finding_and_limitation": {
                        "value": fl["value"],
                        "paragraph_id": fl["paragraph_id"],
                        "quote": fl["quote"],
                    },
                }
            )
        target.write_text(
            json.dumps({"case_id": analysis["case_id"], "cards_count": len(cards), "evidence_cards": cards}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    @staticmethod
    def _write_anomaly_ledger(analysis: dict[str, Any], target: Path) -> None:
        payload = {
            "case_id": analysis["case_id"],
            "recommended_status": analysis["recommended_status"],
            "counts": {
                "documents_total": analysis["documents_total"],
                "readable_documents": analysis["readable_documents_count"],
                "comparable_subsets": len(analysis["comparable_subsets"]),
                "noncomparable_studies": len(analysis["noncomparable_studies"]),
                "unreported_entries": len(analysis["unreported_fields"]),
                "duplicate_versions": len(analysis["duplicate_documents"]),
                "parse_anomalies": len(analysis["parse_anomalies"]),
                "input_errors": len(analysis["input_errors"]),
            },
            "noncomparable_studies": analysis["noncomparable_studies"],
            "unreported_fields": analysis["unreported_fields"],
            "duplicate_documents": analysis["duplicate_documents"],
            "parse_anomalies": analysis["parse_anomalies"],
            "input_errors": analysis["input_errors"],
        }
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    @staticmethod
    def _compose_dossier_markdown(analysis: dict[str, Any]) -> str:
        contract = analysis["output_contract"]
        path_specs = {
            k: spec.get("value") or "synthesis-report.md"
            for k, spec in contract.items()
            if isinstance(spec, dict) and spec.get("type") == "path"
        }
        lines: list[str] = [
            f"# 阶段一可比性等价预检底稿 — `{analysis['case_id']}`",
            "",
            f"- **建议状态 (`status`)**: `{analysis['recommended_status']}` ({analysis['status_reason']})",
            f"- **工单文件**: `{analysis['workorder_path'] or '未提供独立工单文件'}` | **检定轴**: `{analysis['active_axes']}`",
            f"- **契约必含根键 (`output_contract`)**: `{list(contract.keys())}`",
        ]
        if path_specs:
            lines.append(f"- **路径型交付物**: `{json.dumps(path_specs, ensure_ascii=False)}`")
        if analysis["research_question"]:
            lines.extend(["", "## 1. 比较工单问题", analysis["research_question"][:420]])

        lines.extend(["", "## 2. 八轴可比性划分结论（严禁跨异质子群池化）"])
        if analysis["comparable_subsets"]:
            for sub in analysis["comparable_subsets"]:
                lines.append(
                    f"- **可比子集 `{sub['subset_id']}`**: `{sub['document_ids']}` | 模式=`{sub['comparison_mode']}` | 共享基准=`{json.dumps(sub['shared_axes'], ensure_ascii=False)}`"
                )
        else:
            lines.append("- **可比子集**: `[]`（批内无满足全轴等价的文献对，全部文献仅允许独立定性对照）")

        for nc in analysis["noncomparable_studies"]:
            lines.append(
                f"- **拒绝合并 `{nc['source_document_id']}`** (`{nc['verdict']}`, 失配轴=`{nc['mismatched_axes']}`): {nc['refusal_justification']}"
            )
        for dup in analysis["duplicate_documents"]:
            lines.append(f"- **多版本重复告警**: {dup['detail']}")
        for anom in analysis["parse_anomalies"]:
            lines.append(f"- **解析异常 `{anom['source_document_id']}`** (`{anom['filename']}`): `{anom['parse_status']}` — {anom['detail']}")

        lines.extend(["", "## 3. 逐篇隔离轴特征与原文字段锚点（引文必须原样复制）"])
        header_bytes = len(("\n".join(lines) + "\n").encode("utf-8"))
        footer = (
            "\n## 4. 下一步动作\n"
            "1) 单独调用 `write_file` 写出中文报告 `/app/output/synthesis-report.md`（若契约指定其他 `.md` 路径则写该路径），显式分离可比子集与不可比研究；\n"
            "2) 单独调用 `write_file` 写出紧凑 `/app/output/result.json`（覆盖全部契约根键，保留诚实 `[]` 与 `not_reported`）；\n"
            "3) 运行 `finalize --autofix` 完成终审。\n"
        )
        usable_profs = [p for p in analysis["profiles"] if p["readable"]]
        avail = max(600, DOSSIER_UTF8_CAP - 160 - header_bytes - len(footer.encode("utf-8")))
        per_doc_cap = max(260, avail // max(1, len(usable_profs)))
        any_clipped = False

        for prof in usable_profs:
            did = prof["source_document_id"]
            doc_lines = [
                f"### `{did}` (`{prof['filename']}`)",
                f"- 轴摘要: `{json.dumps(prof['axes'], ensure_ascii=False)}`",
            ]
            if prof["unreported_items"]:
                om_str = "; ".join(f"{u['field']}@{u['paragraph_id']}" for u in prof["unreported_items"][:3])
                doc_lines.append(f"- 显式未报告项 (`not_reported`，严禁填0): `{om_str}`")
            used = len(("\n".join(doc_lines) + "\n").encode("utf-8"))
            for sp in prof["representative_spans"]:
                entry = f"- `[{did} | {sp['paragraph_id']}]` {sp['quote']}"
                eb = len((entry + "\n").encode("utf-8"))
                if used + eb > per_doc_cap and used > 180:
                    any_clipped = True
                    break
                doc_lines.append(entry)
                used += eb
            lines.extend(doc_lines)

        if any_clipped:
            lines.append("*(部分长段落已折叠以控制底稿体积；如需更多原文引文可按需读取 `/app/work/indexed_paragraphs.txt`。)*")

        assembled = "\n".join(lines) + "\n" + footer
        if len(assembled.encode("utf-8")) > DOSSIER_UTF8_CAP:
            assembled = assembled.encode("utf-8")[: DOSSIER_UTF8_CAP - 80].decode("utf-8", errors="ignore").rstrip() + "\n"
        return assembled
