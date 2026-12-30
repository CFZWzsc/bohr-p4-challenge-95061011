"""Declarative 7-field extraction, 6-axis comparability precheck, pooling registry and conflict reconciliation."""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass
from typing import Any

from .corpus_loader import LoadedCorpus, VerbatimAnchorIndex
from .schema_models import (
    AXIS_LOOKUP,
    CANONICAL_AXES,
    AxisJudgment,
    AxisVerdict,
    ConflictCategory,
    ConflictItem,
    EvidenceCardItem,
    EvidenceSpan,
    FieldEntry,
    PairAudit,
    PaperRecord,
    ParagraphRecord,
    PoolingRegistryEntry,
    ReportingState,
    RunStatus,
    SynthesisBundle,
    UncertaintyNote,
    cut_word_boundary,
)
from .table_and_field_auditor import (
    CoverageAndAnchorBuilder,
    TabularInspector,
    TargetFieldMatcher,
)


@dataclass(frozen=True, slots=True)
class PatternEntry:
    canonical: str
    display: str
    regex: re.Pattern[str]


POLLUTANT_OR_SUBSTRATE_TABLE: tuple[PatternEntry, ...] = (
    PatternEntry("methylene_blue", "Methylene Blue (MB)", re.compile(r"(?<![a-z])(?:methylene\s+blue|mb)(?![a-z])", re.I)),
    PatternEntry("rhodamine_b", "Rhodamine B (RhB)", re.compile(r"(?<![a-z])(?:rhodamine\s*b|rh-?b)(?![a-z])", re.I)),
    PatternEntry("methyl_orange", "Methyl Orange (MO)", re.compile(r"(?<![a-z])(?:methyl\s+orange|mo)(?![a-z])", re.I)),
    PatternEntry("congo_red", "Congo Red (CR)", re.compile(r"(?<![a-z])(?:congo\s+red)(?![a-z])", re.I)),
    PatternEntry("acid_orange_7", "Acid Orange 7 (AO7)", re.compile(r"(?<![a-z])(?:acid\s+orange\s*7|ao7)(?![a-z])", re.I)),
    PatternEntry("crystal_violet", "Crystal Violet (CV)", re.compile(r"(?<![a-z])(?:crystal\s+violet)(?![a-z])", re.I)),
    PatternEntry("tetracycline", "Tetracycline (TC)", re.compile(r"(?<![a-z])(?:tetracycline)(?![a-z])", re.I)),
    PatternEntry("ciprofloxacin", "Ciprofloxacin (CIP)", re.compile(r"(?<![a-z])(?:ciprofloxacin|cip)(?![a-z])", re.I)),
    PatternEntry("sulfamethoxazole", "Sulfamethoxazole (SMX)", re.compile(r"(?<![a-z])(?:sulfamethoxazole|smx)(?![a-z])", re.I)),
    PatternEntry("bisphenol_a", "Bisphenol A (BPA)", re.compile(r"(?<![a-z])(?:bisphenol\s*a|bpa)(?![a-z])", re.I)),
    PatternEntry("chromium_vi", "Cr(VI)", re.compile(r"Cr\s*\(\s*VI\s*\)|hexavalent\s+chromium", re.I)),
    PatternEntry("phenol", "Phenol", re.compile(r"(?<![a-z])phenol(?![a-z])", re.I)),
    PatternEntry("co2_substrate", "CO2 reduction", re.compile(r"\bCO2(?:RR)?\b|carbon\s+dioxide\s+reduction", re.I)),
    PatternEntry("water_splitting", "H2O/H2 evolution", re.compile(r"\b(?:HER|OER|water\s+splitting|hydrogen\s+evolution)\b", re.I)),
    PatternEntry("litfsi", "LiTFSI salt system", re.compile(r"\bLiTFSI\b", re.I)),
    PatternEntry("liclo4", "LiClO4 salt system", re.compile(r"\bLiClO4\b", re.I)),
    PatternEntry("lipf6", "LiPF6 electrolyte", re.compile(r"\bLiPF6\b", re.I)),
    PatternEntry("imagenet", "ImageNet", re.compile(r"\bImageNet(?:-1K|-21K)?\b", re.I)),
    PatternEntry("cifar10", "CIFAR-10", re.compile(r"\bCIFAR-?10\b", re.I)),
    PatternEntry("cifar100", "CIFAR-100", re.compile(r"\bCIFAR-?100\b", re.I)),
    PatternEntry("mmlu", "MMLU", re.compile(r"\bMMLU\b")),
    PatternEntry("gsm8k", "GSM8K", re.compile(r"\bGSM8K\b", re.I)),
    PatternEntry("squad", "SQuAD", re.compile(r"\bSQuAD(?:\s*2\.0)?\b", re.I)),
    PatternEntry("glue", "GLUE", re.compile(r"\b(?:Super)?GLUE\b")),
    PatternEntry("humaneval", "HumanEval", re.compile(r"\bHumanEval\b", re.I)),
)

MATERIAL_BASE_TABLE: tuple[PatternEntry, ...] = (
    PatternEntry("tio2", "TiO2", re.compile(r"\bTiO2\b|titanium\s+dioxide", re.I)),
    PatternEntry("g_c3n4", "g-C3N4", re.compile(r"\bg-?C3N4\b|graphitic\s+carbon\s+nitride", re.I)),
    PatternEntry("zno", "ZnO", re.compile(r"\bZnO\b|zinc\s+oxide", re.I)),
    PatternEntry("biobr", "BiOBr", re.compile(r"\bBiOBr\b", re.I)),
    PatternEntry("bivo4", "BiVO4", re.compile(r"\bBiVO4\b", re.I)),
    PatternEntry("wo3", "WO3", re.compile(r"\bWO3\b", re.I)),
    PatternEntry("cds", "CdS", re.compile(r"\bCdS\b")),
    PatternEntry("fe3o4", "Fe3O4", re.compile(r"\bFe3O4\b")),
    PatternEntry("llzo", "LLZO", re.compile(r"\bLLZO\b|Li7La3Zr2O12", re.I)),
    PatternEntry("latp", "LATP", re.compile(r"\bLATP\b|Li1\.3Al0\.3Ti1\.7", re.I)),
    PatternEntry("lagp", "LAGP", re.compile(r"\bLAGP\b", re.I)),
    PatternEntry("nmc", "NMC cathode", re.compile(r"\bNMC(?:811|622|532|111)?\b")),
    PatternEntry("lfp", "LiFePO4 (LFP)", re.compile(r"\b(?:LiFePO4|LFP)\b")),
    PatternEntry("biochar", "Biochar", re.compile(r"\bbiochar\b", re.I)),
    PatternEntry("graphene", "Graphene/GO", re.compile(r"\b(?:graphene|rGO|GO)\b")),
    PatternEntry("mof", "MOF", re.compile(r"\b(?:MOF|ZIF-8|UiO-66|MIL-101)\b")),
    PatternEntry("perovskite", "Perovskite", re.compile(r"\bperovskite\b", re.I)),
    PatternEntry("electrode", "Electrode", re.compile(r"\b(?:electrode|cathode|anode)\b", re.I)),
)

MORPHOLOGY_MODIFIERS: tuple[str, ...] = (
    "anatase", "rutile", "brookite", "p25", "mesoporous", "nanoparticles",
    "nanorods", "nanosheets", "peo", "pvdf", "doped", "hollow", "core-shell",
    "ag-modified", "single-atom", "hierarchical",
)

WORD_TO_INT: dict[str, int] = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}

OMISSION_RX = re.compile(
    r"\b(?:not\s+reported|was\s+not\s+reported|were\s+not\s+reported|omitted|unreported|"
    r"not\s+stated|not\s+provided|not\s+measured|unavailable|absent)\b|未报告|未提供|未测定|未说明",
    re.I,
)

MULTI_DOC_CUE_RX = re.compile(
    r"多篇|多文档|两篇|对比矩阵|比较工单|compare\s+.+\s+and\s+|multi-?document|multiple\s+(?:research\s+)?papers|comparison\s+matrix|pool(?:ing)?",
    re.I,
)

VISUAL_REF_RX = re.compile(r"\b(?:Figure|Fig\.|Table|Supplementary\s+(?:Figure|Fig\.|Table))\s*\d+[A-Za-z]?|图\s*\d+|表\s*\d+", re.I)

CLAUSE_SPLIT_RX = re.compile(r";\s+|,\s*(?=(?:while|whereas|although|however|but)\b)", re.I)

OMISSION_SUBJECT_RX = re.compile(
    r"^(?:while|whereas|although|however|and|but)?\s*(.+?)\s+(?:was|were|is|are|remained)?\s*"
    r"(?:not\s+reported|omitted|unreported|not\s+stated|not\s+provided|not\s+measured|unavailable|absent)\b",
    re.I,
)


@dataclass(slots=True)
class SentenceRef:
    para: ParagraphRecord
    text: str


class CommonFieldExtractor:
    """Extracts 7 shared research fields per paper with strict 3-state reporting semantics."""

    def __init__(self, anchor_index: VerbatimAnchorIndex) -> None:
        self._anchors = anchor_index

    @staticmethod
    def _flatten_sentences(paras: list[ParagraphRecord]) -> list[SentenceRef]:
        refs: list[SentenceRef] = []
        for para in paras:
            raw = para.raw_text
            pos = 0
            for m in re.finditer(r"(?<=[.!?。！？])\s+|\r?\n+", raw):
                piece = raw[pos : m.start()].strip()
                if piece:
                    refs.append(SentenceRef(para=para, text=piece))
                pos = m.end()
            tail = raw[pos:].strip()
            if tail:
                refs.append(SentenceRef(para=para, text=tail))
        return refs

    @staticmethod
    def _first_match(refs: list[SentenceRef], rx: re.Pattern[str]) -> tuple[SentenceRef | None, re.Match[str] | None]:
        for ref in refs:
            hit = rx.search(ref.text)
            if hit:
                return ref, hit
        return None, None

    @staticmethod
    def _find_omission_for(refs: list[SentenceRef], topic_rx: re.Pattern[str]) -> SentenceRef | None:
        for ref in refs:
            if topic_rx.search(ref.text) and OMISSION_RX.search(ref.text):
                return ref
        return None

    def extract_paper(
        self,
        doc_id: str,
        filename: str,
        title: str,
        paras: list[ParagraphRecord],
        full_text: str,
    ) -> PaperRecord:
        refs = self._flatten_sentences(paras)
        fallback_para = paras[0] if paras else ParagraphRecord("P000", doc_id, filename, "none", "")

        mat_family, mat_display = self._detect_from_table(full_text, MATERIAL_BASE_TABLE)
        modifiers = [m for m in MORPHOLOGY_MODIFIERS if re.search(rf"\b{re.escape(m)}\b", full_text, re.I)]
        sub_key, sub_display = self._detect_from_table(full_text, POLLUTANT_OR_SUBSTRATE_TABLE)
        task_family = self._classify_task(full_text)

        # 1. research_object
        obj_ref, _ = self._first_match(
            refs,
            re.compile(r"TiO2|LLZO|LATP|catalyst|electrolyte|electrode|degradation|photolysis|adsorption|benchmark|cohort|alloy|study", re.I),
        )
        obj_parts = [p for p in (" ".join(modifiers[:2]).strip(), mat_display) if p]
        obj_core = " ".join(obj_parts) if obj_parts else (cut_word_boundary(title, 90) if title else "")
        if sub_display and obj_core:
            obj_val = f"{obj_core} ({sub_display})"
        else:
            obj_val = obj_core or sub_display
        f_object = self._build_entry(
            "research_object",
            obj_val if obj_val else None,
            None,
            obj_ref.para if obj_ref else fallback_para,
            obj_ref.text if obj_ref else "",
            attributes={"task_domain": task_family, "material_family": mat_family or None, "target_substrate": sub_key or None},
        )

        # 2. data_source
        rep_val, rep_n, rep_ref, rep_state, rep_note = self._extract_data_source(refs, full_text, sub_display)
        f_data = FieldEntry(
            field_name="data_source",
            reporting_state=rep_state,
            value=rep_val if rep_state is ReportingState.REPORTED else None,
            unit="replicates" if rep_state is ReportingState.REPORTED and rep_n is not None else None,
            anchor=self._anchors.make_exact_span(rep_ref.para, rep_ref.text) if rep_ref else (
                self._anchors.make_exact_span(fallback_para) if paras else None
            ),
            note=rep_note,
            attributes={"replicate_n": rep_n},
        )

        # 3. method_setting
        f_method, dosage_info = self._extract_method_setting(refs, fallback_para, mat_display, modifiers)

        # 4. experimental_condition
        f_cond, cond_signals = self._extract_experimental_condition(refs, fallback_para)

        # 5. evaluation_metric
        f_metric, metric_signals = self._extract_evaluation_metric(refs, fallback_para)

        # 6. main_conclusion
        f_concl = self._extract_main_conclusion(refs, fallback_para)

        # 7. limitation & explicit unreported statements
        f_lim, unreported_records = self._extract_limitations(refs, fallback_para, doc_id)

        fields = {
            "research_object": f_object,
            "data_source": f_data,
            "method_setting": f_method,
            "experimental_condition": f_cond,
            "evaluation_metric": f_metric,
            "main_conclusion": f_concl,
            "limitation": f_lim,
        }

        signals: dict[str, Any] = {
            "task_domain": task_family,
            "material_family": mat_family,
            "material_display": mat_display,
            "material_modifiers": modifiers,
            "substrate_key": sub_key,
            "substrate_display": sub_display,
            "replicate_n": rep_n,
            "dosage_value": dosage_info.get("dosage_value"),
            "dosage_unit": dosage_info.get("dosage_unit"),
            "dosage_omitted": dosage_info.get("dosage_omitted", False),
            **cond_signals,
            **metric_signals,
        }

        return PaperRecord(
            source_document_id=doc_id,
            filename=filename,
            title=title,
            fields=fields,
            signals=signals,
            unreported_statements=unreported_records,
        )

    @staticmethod
    def _detect_from_table(text: str, table: tuple[PatternEntry, ...]) -> tuple[str, str]:
        for entry in table:
            if entry.regex.search(text):
                return entry.canonical, entry.display
        return "", ""

    @staticmethod
    def _classify_task(text: str) -> str:
        low = text.lower()
        if any(k in low for k in ("photocataly", "photolysis", "dye degradation", "degradation efficiency", "mb degradation", "rhb")):
            return "photocatalytic_pollutant_degradation"
        if any(k in low for k in ("solid electrolyte", "ionic conductivity", "area-specific resistance", "llzo", "latp")):
            return "solid_state_electrolyte_characterization"
        if any(k in low for k in ("cycling stability", "initial capacity", "cycles at", "coulombic efficiency", "specific capacity", "electrode")):
            return "electrochemical_cycling_performance"
        if any(k in low for k in ("overpotential", "tafel slope", "faradaic efficiency", "hydrogen evolution", "co2 reduction", "electrocataly")):
            return "electrocatalysis_evaluation"
        if any(k in low for k in ("adsorption", "isotherm", "langmuir", "freundlich", "adsorption capacity")):
            return "adsorption_removal"
        if any(k in low for k in ("randomized", "hazard ratio", "cohort", "patients", "placebo", "clinical trial", "odds ratio")):
            return "clinical_outcome_study"
        if any(k in low for k in ("accuracy", "f1", "bleu", "rouge", "benchmark", "dataset", "transformer", "fine-tuning")):
            return "ml_benchmark_evaluation"
        if any(k in low for k in ("tensile strength", "young's modulus", "yield strength", "fracture toughness", "elongation")):
            return "mechanical_property_testing"
        if any(k in low for k in ("conversion", "selectivity", "turnover frequency", "heterogeneous catal")):
            return "heterogeneous_catalysis"
        return "empirical_study"

    def _build_entry(
        self,
        name: str,
        value: Any,
        unit: str | None,
        para: ParagraphRecord,
        sentence: str,
        note: str = "",
        attributes: dict[str, Any] | None = None,
    ) -> FieldEntry:
        state = ReportingState.REPORTED if value not in (None, "") else ReportingState.NOT_REPORTED
        span = self._anchors.make_exact_span(para, sentence) if para.raw_text else None
        return FieldEntry(
            field_name=name,
            reporting_state=state,
            value=value if state is ReportingState.REPORTED else None,
            unit=unit if state is ReportingState.REPORTED else None,
            anchor=span,
            note=note if note else ("" if state is ReportingState.REPORTED else "not reported in source text"),
            attributes=attributes or {},
        )

    def _extract_data_source(
        self,
        refs: list[SentenceRef],
        full_text: str,
        sub_display: str = "",
    ) -> tuple[str | None, int | None, SentenceRef | None, ReportingState, str]:
        omission_ref = self._find_omission_for(refs, re.compile(r"replicate|sample\s+size|\bn\s*=|batch|cohort|repeat", re.I))
        provenance = self._infer_sample_provenance(full_text, sub_display)
        err_m = re.search(r"error\s+(?:was\s+)?(?:below|<|<=|±|\+/-)\s*\d+(?:\.\d+)?\s*%", full_text, re.I)

        n_rx = re.compile(r"\b[nN]\s*=\s*(\d+)\b(?:\s*(replicates?|samples?|cells?|trials?|batches?|patients?|subjects?))?")
        ref_n, m_n = self._first_match(refs, n_rx)
        if ref_n and m_n:
            num = int(m_n.group(1))
            label = (m_n.group(2) or "replicates").strip()
            parts = [p for p in (provenance, f"n = {num} {label}", err_m.group(0) if err_m else "") if p]
            return "; ".join(parts), num, ref_n, ReportingState.REPORTED, ""

        word_rep_rx = re.compile(
            r"repeated\s+(one|two|three|four|five|six|seven|eight|nine|ten|\d+)\s+times|in\s+(triplicate|duplicate)",
            re.I,
        )
        ref_w, m_w = self._first_match(refs, word_rep_rx)
        if ref_w and m_w:
            if m_w.group(2):
                num = 3 if m_w.group(2).lower() == "triplicate" else 2
            else:
                tok = m_w.group(1).lower()
                num = int(tok) if tok.isdigit() else WORD_TO_INT.get(tok, 3)
            parts = [p for p in (provenance, f"n = {num} repeated measurements", err_m.group(0) if err_m else "") if p]
            return "; ".join(parts), num, ref_w, ReportingState.REPORTED, ""

        if omission_ref is not None:
            note_txt = (
                f"test medium/source: {provenance}; replicate count explicitly not reported"
                if provenance
                else "explicitly stated as not reported in source document"
            )
            return None, None, omission_ref, ReportingState.NOT_REPORTED, note_txt

        ds_ref, _ = self._first_match(refs, re.compile(r"dataset|corpus|table\s+\d+|samples?\s+from|collected\s+from|cohort", re.I))
        if ds_ref:
            return cut_word_boundary(ds_ref.text, 140), None, ds_ref, ReportingState.REPORTED, "sample/replicate count n not explicitly stated"
        if provenance:
            return provenance, None, refs[0] if refs else None, ReportingState.REPORTED, "replicate count n not reported"
        return None, None, None, ReportingState.NOT_REPORTED, "sample size and replicate count not reported"

    @staticmethod
    def _infer_sample_provenance(full_text: str, sub_display: str) -> str:
        med_m = re.search(
            r"(\d+(?:\.\d+)?\s*(?:mg/[Ll]|ppm|mol/[Ll]|mM|µM|uM)\s+[A-Za-z0-9\-\s()]{2,36}?(?:aqueous\s+solution|solution|electrolyte))",
            full_text,
        )
        if med_m:
            return cut_word_boundary(med_m.group(1), 64)
        cell_m = re.search(r"(symmetric\s+Li\|Li\s+cells|coin\s+cells|pouch\s+cells|electrochemical\s+cells)", full_text, re.I)
        if cell_m:
            return cell_m.group(1)
        tbl_m = re.search(r"(Table\s+\d+\s+lists\s+the\s+sample\s+names|sample\s+names\s+in\s+Table\s+\d+)", full_text, re.I)
        if tbl_m:
            return "samples listed in Table 1"
        if sub_display:
            return f"{sub_display} test medium"
        return ""

    def _extract_method_setting(
        self,
        refs: list[SentenceRef],
        fallback_para: ParagraphRecord,
        mat_display: str,
        modifiers: list[str],
    ) -> tuple[FieldEntry, dict[str, Any]]:
        dosage_rx = re.compile(
            r"\b(\d+(?:\.\d+)?)\s*(g/L|g\s*L\^-?1|mg/mL|mg/cm2|mg\s*cm\^-?2|wt%|mol%)(?=\s|[,.;)]|$)",
            re.I,
        )
        thick_rx = re.compile(r"\b(\d+(?:\.\d+)?)\s*(µm|um|mm)\s*(?:thick|thickness|membrane|pellet|film)?", re.I)
        model_rx = re.compile(
            r"pseudo[- ]first[- ]order|Langmuir|Freundlich|EIS|electrochemical\s+impedance|symmetric\s+Li\|Li|"
            r"double-blind|randomized|transformer|baseline|control\s+group",
            re.I,
        )
        omit_load = self._find_omission_for(refs, re.compile(r"loading|dosage|dose|thickness|catalyst\s+mass", re.I))

        ref_d, m_d = self._first_match(refs, dosage_rx)
        ref_t, m_t = self._first_match(refs, thick_rx)
        ref_m, m_m = self._first_match(refs, model_rx)

        parts: list[str] = []
        info: dict[str, Any] = {"dosage_value": None, "dosage_unit": None, "dosage_omitted": bool(omit_load)}
        primary_ref = ref_d or ref_t or ref_m or omit_load
        unit_out: str | None = None

        if mat_display:
            mod_prefix = " ".join(modifiers[:2])
            parts.append(f"{mod_prefix} {mat_display}".strip())
        if m_d:
            val_f = float(m_d.group(1))
            u_str = m_d.group(2).replace(" ", "")
            info["dosage_value"] = val_f
            info["dosage_unit"] = u_str
            unit_out = u_str
            parts.append(f"loading {m_d.group(1)} {u_str}")
        elif omit_load:
            parts.append("loading/dosage explicitly omitted (not_reported)")
        if m_t:
            parts.append(f"thickness {m_t.group(1)} {m_t.group(2)}")
        if m_m:
            parts.append(f"model/protocol {m_m.group(0)}")

        if parts and not (len(parts) == 1 and omit_load):
            return (
                self._build_entry(
                    "method_setting",
                    "; ".join(parts),
                    unit_out,
                    primary_ref.para if primary_ref else fallback_para,
                    primary_ref.text if primary_ref else "",
                    note="catalyst loading/dosage not_reported" if omit_load and not m_d else "",
                    attributes={"dosage_omitted": bool(omit_load)},
                ),
                info,
            )

        if omit_load:
            return (
                FieldEntry(
                    field_name="method_setting",
                    reporting_state=ReportingState.NOT_REPORTED,
                    value=None,
                    unit=None,
                    anchor=self._anchors.make_exact_span(omit_load.para, omit_load.text),
                    note="catalyst loading/dosage explicitly not reported",
                    attributes={"dosage_omitted": True},
                ),
                info,
            )
        return self._build_entry("method_setting", None, None, fallback_para, ""), info

    def _extract_experimental_condition(
        self,
        refs: list[SentenceRef],
        fallback_para: ParagraphRecord,
    ) -> tuple[FieldEntry, dict[str, Any]]:
        conc_rx = re.compile(r"\b(\d+(?:\.\d+)?)\s*(mg/[Ll]|ppm|mol/[Ll]|mM|µM|uM)\b")
        temp_rx = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:°C|℃|degC|K)\b")
        ph_rx = re.compile(r"\bpH\s*[=:~]?\s*(\d+(?:\.\d+)?)\b")
        wave_rx = re.compile(r"\b(\d{3,4})\s*nm\s*(UV-A|UV-B|UV-C|UV|visible)?", re.I)
        light_rx = re.compile(r"\b(UV-A|UV\s+light|visible\s+Xe\s+lamp|Xe\s+lamp|visible\s+light|simulated\s+sunlight)\b", re.I)
        dur_rx = re.compile(r"(?:for|after|under|over)\s+(\d+(?:\.\d+)?)\s*(min|h|hr|hours|days)\b", re.I)
        cyc_rx = re.compile(r"\b(\d+)\s*cycles?\b(?:[^.]{0,30}?\bat\s+(\d+(?:\.\d+)?)\s*(A/g|mA/g|mA/cm2|C))?", re.I)

        r_conc, m_conc = self._first_match(refs, conc_rx)
        r_temp, m_temp = self._first_match(refs, temp_rx)
        r_ph, m_ph = self._first_match(refs, ph_rx)
        r_wave, m_wave = self._first_match(refs, wave_rx)
        r_light, m_light = self._first_match(refs, light_rx)
        r_dur, m_dur = self._first_match(refs, dur_rx)
        r_cyc, m_cyc = self._first_match(refs, cyc_rx)

        cond_items: list[str] = []
        sig: dict[str, Any] = {
            "concentration": None,
            "temperature_c": None,
            "ph_value": None,
            "irradiation": None,
            "duration_min": None,
            "cycles": None,
            "current_density": None,
        }

        if m_conc:
            sig["concentration"] = f"{m_conc.group(1)} {m_conc.group(2)}"
            cond_items.append(f"initial concentration {sig['concentration']}")
        if m_temp:
            sig["temperature_c"] = float(m_temp.group(1))
            cond_items.append(f"temperature {m_temp.group(0)}")
        if m_ph:
            sig["ph_value"] = float(m_ph.group(1))
            cond_items.append(f"pH {m_ph.group(1)}")
        if m_wave:
            irrad = f"{m_wave.group(1)} nm {(m_wave.group(2) or '').strip()}".strip()
            sig["irradiation"] = irrad
            cond_items.append(f"irradiation {irrad}")
        elif m_light:
            sig["irradiation"] = m_light.group(1)
            cond_items.append(f"irradiation {m_light.group(1)}")
        if m_dur:
            val_d = float(m_dur.group(1))
            unit_d = m_dur.group(2).lower()
            if unit_d in ("h", "hr", "hours"):
                sig["duration_min"] = val_d * 60.0
            elif unit_d == "days":
                sig["duration_min"] = val_d * 1440.0
            else:
                sig["duration_min"] = val_d
            cond_items.append(f"duration {m_dur.group(1)} {m_dur.group(2)}")
        if m_cyc:
            sig["cycles"] = int(m_cyc.group(1))
            c_txt = f"{m_cyc.group(1)} cycles"
            if m_cyc.group(2) and m_cyc.group(3):
                sig["current_density"] = f"{m_cyc.group(2)} {m_cyc.group(3)}"
                c_txt += f" at {sig['current_density']}"
            cond_items.append(c_txt)

        anchor_ref = r_conc or r_temp or r_ph or r_wave or r_light or r_dur or r_cyc
        unit_out = m_conc.group(2) if m_conc else ("°C" if m_temp else (m_dur.group(2) if m_dur else None))
        entry = self._build_entry(
            "experimental_condition",
            "; ".join(cond_items) if cond_items else None,
            unit_out,
            anchor_ref.para if anchor_ref else fallback_para,
            anchor_ref.text if anchor_ref else "",
            attributes={k: v for k, v in sig.items() if v is not None},
        )
        return entry, sig

    def _extract_evaluation_metric(
        self,
        refs: list[SentenceRef],
        fallback_para: ParagraphRecord,
    ) -> tuple[FieldEntry, dict[str, Any]]:
        rate_rx = re.compile(r"rate\s+constant[^.,;]{0,50}?\b(\d+(?:\.\d+)?)\s*(min\^-?1|h\^-?1|s\^-?1)", re.I)
        cond_rx = re.compile(
            r"ionic\s+conductivity[^.,;]{0,50}?\b(\d+(?:\.\d+)?(?:e[+-]?\d+)?)\s*(mS/cm|S/cm|S\s*cm\^-?1)",
            re.I,
        )
        asr_rx = re.compile(
            r"(?:area[- ]specific\s+resistance|ASR)[^.,;]{0,40}?\b(\d+(?:\.\d+)?)\s*(ohm[·*]cm\^?2|Ω[·*]cm\^?2|ohm\s*cm2)",
            re.I,
        )
        spec_cap_rx = re.compile(r"(?:specific\s+capacity|discharge\s+capacity)[^.,;]{0,40}?\b(\d+(?:\.\d+)?)\s*(mAh/g|mAh\s*g\^-?1)", re.I)
        adsorp_rx = re.compile(r"(?:adsorption\s+capacity|q_?max|q_?e)[^.,;]{0,40}?\b(\d+(?:\.\d+)?)\s*(mg/g|mmol/g)", re.I)
        h2_rx = re.compile(r"(?:evolution\s+rate|yield\s+rate|production\s+rate)[^.,;]{0,40}?\b(\d+(?:\.\d+)?)\s*(umol/g/h|µmol/g/h|mmol/g/h)", re.I)
        overpot_rx = re.compile(r"overpotential[^.,;]{0,40}?\b(\d+(?:\.\d+)?)\s*(mV)\b", re.I)
        strength_rx = re.compile(r"(?:tensile\s+strength|yield\s+strength|modulus)[^.,;]{0,40}?\b(\d+(?:\.\d+)?)\s*(MPa|GPa)\b", re.I)
        clin_rx = re.compile(r"\b(hazard\s+ratio|odds\s+ratio|risk\s+ratio|HR|OR|RR|IC50|EC50)\b[^.,;]{0,25}?\b(\d+(?:\.\d+)?)\s*(nM|µM|uM|mg/L)?", re.I)
        ret_rx = re.compile(r"retained\s+(\d+(?:\.\d+)?)\s*%\s*of\s+(?:its\s+)?initial\s+capacity", re.I)
        rem_rx = re.compile(
            r"(?:achieved|reached|exhibited|showed|obtained)[^.,;]{0,35}?\b(\d+(?:\.\d+)?)\s*%\s*(?:[A-Za-z0-9\-]+\s+)?(?:degradation|removal|efficiency|conversion|selectivity|yield)",
            re.I,
        )
        ml_rx = re.compile(r"\b(accuracy|F1(?:-score)?|AUC(?:-ROC)?|BLEU|ROUGE(?:-[12L])?|RMSE|MAE)\b[^.,;]{0,25}?\b(\d+(?:\.\d+)?)\s*(%)?", re.I)

        detectors: tuple[tuple[str, str, re.Pattern[str]], ...] = (
            ("kinetic_rate_constant", "inverse_time", rate_rx),
            ("ionic_conductivity", "conductivity", cond_rx),
            ("area_specific_resistance", "area_resistance", asr_rx),
            ("specific_capacity", "gravimetric_capacity", spec_cap_rx),
            ("adsorption_capacity", "adsorption_capacity", adsorp_rx),
            ("catalytic_yield_rate", "molar_yield_rate", h2_rx),
            ("overpotential", "voltage", overpot_rx),
            ("mechanical_strength", "stress", strength_rx),
            ("clinical_effect", "effect_ratio", clin_rx),
            ("capacity_retention_pct", "percent", ret_rx),
            ("endpoint_removal_pct", "percent", rem_rx),
            ("ml_score", "dimensionless", ml_rx),
        )

        for metric_kind, dim_kind, rx in detectors:
            for ref in refs:
                hit = rx.search(ref.text)
                if not hit:
                    continue
                clause_start = max(0, hit.start() - 20)
                clause_end = min(len(ref.text), hit.end() + 35)
                if OMISSION_RX.search(ref.text[clause_start:clause_end]) and not re.search(
                    r"reached|achieved|measured|retained|exhibited|was\s+\d",
                    ref.text[clause_start:hit.end()],
                    re.I,
                ):
                    continue
                match metric_kind:
                    case "capacity_retention_pct" | "endpoint_removal_pct":
                        num_str, unit_str = hit.group(1), "%"
                    case "ml_score":
                        metric_kind = f"ml_{hit.group(1).lower().replace('-', '_')}"
                        num_str, unit_str = hit.group(2), hit.group(3) or "score"
                        dim_kind = "percent" if unit_str == "%" else "dimensionless"
                    case "clinical_effect":
                        metric_kind = f"clinical_{hit.group(1).lower().replace(' ', '_')}"
                        num_str, unit_str = hit.group(2), hit.group(3) or "ratio"
                        dim_kind = "concentration" if hit.group(3) else "ratio"
                    case _:
                        num_str, unit_str = hit.group(1), hit.group(2)
                display_val = f"{num_str} {unit_str}".strip() if unit_str != "%" else f"{num_str}%"
                sig = {
                    "metric_family": metric_kind,
                    "metric_numeric": float(num_str),
                    "metric_unit": unit_str,
                    "unit_dimension": dim_kind,
                }
                entry = self._build_entry(
                    "evaluation_metric",
                    display_val,
                    unit_str,
                    ref.para,
                    ref.text,
                    attributes=sig,
                )
                return entry, sig

        # Generic fallback: explicit percentage NOT inside an omission clause
        for ref in refs:
            if OMISSION_RX.search(ref.text):
                continue
            m_pct = re.search(r"\b(\d+(?:\.\d+)?)\s*%", ref.text)
            if m_pct:
                sig = {
                    "metric_family": "generic_percent",
                    "metric_numeric": float(m_pct.group(1)),
                    "metric_unit": "%",
                    "unit_dimension": "percent",
                }
                return self._build_entry("evaluation_metric", f"{m_pct.group(1)}%", "%", ref.para, ref.text, attributes=sig), sig

        return (
            FieldEntry(
                field_name="evaluation_metric",
                reporting_state=ReportingState.NOT_REPORTED,
                value=None,
                unit=None,
                anchor=self._anchors.make_exact_span(fallback_para) if fallback_para.raw_text else None,
                note="no quantitative evaluation metric reported in text",
                attributes={"metric_family": "not_reported", "metric_numeric": None, "metric_unit": None, "unit_dimension": "unknown"},
            ),
            {"metric_family": "not_reported", "metric_numeric": None, "metric_unit": None, "unit_dimension": "unknown"},
        )

    def _extract_main_conclusion(self, refs: list[SentenceRef], fallback_para: ParagraphRecord) -> FieldEntry:
        concl_rx = re.compile(
            r"main\s+finding|conclud|achieved|reached|retained|demonstrat|outperform|higher\s+than|superior|exhibited|measured",
            re.I,
        )
        ref, _ = self._first_match(refs, concl_rx)
        if ref:
            return self._build_entry("main_conclusion", cut_word_boundary(ref.text, 220), None, ref.para, ref.text)
        if refs:
            return self._build_entry("main_conclusion", cut_word_boundary(refs[-1].text, 220), None, refs[-1].para, refs[-1].text)
        return self._build_entry("main_conclusion", None, None, fallback_para, "")

    def _extract_limitations(
        self,
        refs: list[SentenceRef],
        fallback_para: ParagraphRecord,
        doc_id: str,
    ) -> tuple[FieldEntry, list[dict[str, Any]]]:
        lim_rx = re.compile(
            r"not\s+reported|omitted|unreported|not\s+measured|limitation|limited\s+by|"
            r"caveat|synthetic\s+and\s+is\s+used\s+only|未报告|局限",
            re.I,
        )
        clause_hits: list[tuple[ParagraphRecord, str]] = []
        atomic_omissions: list[dict[str, Any]] = []

        for ref in refs:
            if ref.text.lstrip().startswith("#") or not lim_rx.search(ref.text):
                continue
            clauses = [c.strip() for c in CLAUSE_SPLIT_RX.split(ref.text) if c.strip()]
            matched_clauses = [c for c in clauses if lim_rx.search(c)]
            if not matched_clauses:
                matched_clauses = [ref.text]
            for clause in matched_clauses:
                clause_hits.append((ref.para, clause))
                for topic in self._split_omitted_topics(clause):
                    atomic_omissions.append({
                        "topic": topic,
                        "source_document_id": doc_id,
                        "paragraph_id": ref.para.paragraph_id,
                        "locator": ref.para.locator,
                        "verbatim_quote": clause if clause in ref.para.raw_text else ref.text,
                    })

        if clause_hits:
            first_para, first_clause = clause_hits[0]
            summary = "; ".join(cut_word_boundary(cl, 150) for _, cl in clause_hits[:3])
            quote_src = first_clause if first_clause in first_para.raw_text else first_para.raw_text
            return (
                self._build_entry(
                    "limitation",
                    summary,
                    None,
                    first_para,
                    quote_src,
                    attributes={"explicit_gap_count": len(atomic_omissions) or len(clause_hits)},
                ),
                atomic_omissions[:10],
            )
        return (
            FieldEntry(
                field_name="limitation",
                reporting_state=ReportingState.NOT_REPORTED,
                value=None,
                unit=None,
                anchor=self._anchors.make_exact_span(fallback_para) if fallback_para.raw_text else None,
                note="no explicit limitation statement found; per-cell reporting_state records unreported fields",
                attributes={"explicit_gap_count": 0},
            ),
            [],
        )

    @staticmethod
    def _split_omitted_topics(clause: str) -> list[str]:
        m = OMISSION_SUBJECT_RX.search(clause.strip())
        if not m:
            if OMISSION_RX.search(clause):
                return [cut_word_boundary(clause, 90)]
            return []
        subject = m.group(1).strip(" :;-")
        raw_parts = re.split(r"\s+and\s+|,\s*(?:and\s+)?|、|以及", subject, flags=re.I)
        topics = [cut_word_boundary(p.strip(" ,;:"), 80) for p in raw_parts if len(p.strip()) >= 3]
        return topics or [cut_word_boundary(subject, 90)]


class SixAxisComparabilityEngine:
    """Runs 6-axis comparability precheck, equivalence subset partitioning, table/field auditing and reconciliation."""

    def audit_corpus(self, corpus: LoadedCorpus, anchor_index: VerbatimAnchorIndex) -> SynthesisBundle:
        extractor = CommonFieldExtractor(anchor_index)
        papers: list[PaperRecord] = []
        filenames_by_doc: dict[str, str] = {}
        for mdoc in corpus.manifest:
            filenames_by_doc[mdoc.source_document_id] = mdoc.filename
            if not mdoc.readable:
                continue
            paras = corpus.paragraphs_by_doc.get(mdoc.source_document_id, [])
            raw_text = corpus.raw_text_by_doc.get(mdoc.source_document_id, "")
            papers.append(extractor.extract_paper(mdoc.source_document_id, mdoc.filename, mdoc.title, paras, raw_text))

        requested_axes = self._resolve_requested_axes(corpus.workorder_data)
        pair_audits = [
            self._audit_pair(doc_a, doc_b, requested_axes)
            for doc_a, doc_b in itertools.combinations(papers, 2)
        ]
        subsets = self._partition_comparable_subsets(papers, pair_audits)
        pooling_decision = self._decide_pooling_policy(papers, pair_audits, subsets)
        pooling_registry = self._build_pooling_registry(papers, pair_audits, subsets)
        conflicts = self._reconcile_conflicts(papers, pair_audits)
        cards = self._build_evidence_cards(papers)

        # Tabular locator extraction, optional target-fields.json / workorder custom fields & cross-checks
        tab_inspector = TabularInspector()
        extracted_tables = tab_inspector.extract_tables(corpus.raw_text_by_doc, corpus.paragraphs_by_doc, filenames_by_doc)
        field_matcher = TargetFieldMatcher()
        custom_fields, tf_tab_conf, tf_val_conf = field_matcher.extract_requested_fields(
            corpus.target_fields_specs, corpus.paragraphs, extracted_tables
        )
        corp_tab_conf, corp_val_conf = field_matcher.audit_corpus_tables(papers, extracted_tables)
        table_conflicts = tf_tab_conf + corp_tab_conf
        value_conflicts = tf_val_conf + corp_val_conf

        uncertainties = list(corpus.uncertainties)
        explicit_omissions: list[dict[str, Any]] = []
        for paper in papers:
            explicit_omissions.extend(paper.unreported_statements)
        uncertainties.extend(self._collect_matrix_uncertainties(corpus, papers, pair_audits))

        for tc in table_conflicts:
            uncertainties.append(
                UncertaintyNote(
                    kind="table_slot_conflict",
                    item=f"{tc.get('source_document_id', '')}:{tc.get('table_id', '')}",
                    detail=str(tc.get("detail") or "Divergent values detected in same table slot"),
                    resolution="Retained all conflicting table values without arbitrary selection",
                    documents=[str(tc["source_document_id"])] if tc.get("source_document_id") else [],
                )
            )
        for vc in value_conflicts:
            uncertainties.append(
                UncertaintyNote(
                    kind="text_vs_table_value_conflict",
                    item=f"{vc.get('source_document_id', '')}:{vc.get('field_id', '')}",
                    detail=f"Prose value ({vc.get('text_value')}) differs from table {vc.get('table_id')} value ({vc.get('table_value')})",
                    resolution="Flagged prose-vs-table discrepancy in anomaly-report.json for verification",
                    documents=[str(vc["source_document_id"])] if vc.get("source_document_id") else [],
                )
            )

        case_id = str(corpus.case_data.get("case_id") or corpus.workorder_data.get("case_id") or "unknown-case")
        question = str(
            corpus.workorder_data.get("question")
            or corpus.case_data.get("task_instruction")
            or cut_word_boundary(corpus.task_text, 280)
            or "Multi-document comparison and comparability synthesis"
        )
        multi_doc_required = self._is_multi_doc_required(corpus)
        status, status_reason = self._determine_status(corpus, papers, multi_doc_required)
        exec_summary = self._compose_executive_summary(papers, pair_audits, subsets, pooling_decision, status_reason)

        coverage_info = CoverageAndAnchorBuilder.build_coverage(corpus.manifest, corpus.paragraphs_by_doc)
        preserved_anchors = CoverageAndAnchorBuilder.extract_preserved_anchors(corpus.paragraphs, cap=36)
        open_questions = CoverageAndAnchorBuilder.extract_open_questions(
            corpus.task_text, str(corpus.case_data.get("task_instruction") or ""), str(corpus.workorder_data.get("question") or "")
        )
        wo_req_fields = [str(s.get("field_id") or s.get("name") or "") for s in corpus.target_fields_specs if s]

        return SynthesisBundle(
            case_id=case_id,
            question=question,
            requested_axes=requested_axes,
            manifest=corpus.manifest,
            papers=papers,
            pair_audits=pair_audits,
            comparable_subsets=subsets,
            pooling_decision=pooling_decision,
            conflicts=conflicts,
            evidence_cards=cards,
            uncertainties=uncertainties,
            executive_summary=exec_summary,
            status=status,
            status_reason=status_reason,
            multi_doc_required=multi_doc_required,
            explicit_unreported_conditions=explicit_omissions,
            pooling_registry=pooling_registry,
            extracted_tables=extracted_tables,
            custom_target_fields=custom_fields,
            table_conflicts=table_conflicts,
            value_conflicts=value_conflicts,
            preserved_anchors=preserved_anchors,
            coverage_info=coverage_info,
            open_questions=open_questions,
            workorder_requested_fields=wo_req_fields,
        )

    @staticmethod
    def _resolve_requested_axes(workorder: dict[str, Any]) -> list[str]:
        raw_axes = workorder.get("comparability_axes") if isinstance(workorder, dict) else None
        if isinstance(raw_axes, list) and raw_axes:
            cleaned = [str(a).strip().lower() for a in raw_axes if str(a).strip()]
            for item in CANONICAL_AXES:
                if item.axis_id not in cleaned:
                    cleaned.append(item.axis_id)
            return cleaned
        return [item.axis_id for item in CANONICAL_AXES]

    def _audit_pair(self, doc_a: PaperRecord, doc_b: PaperRecord, axes: list[str]) -> PairAudit:
        judgments: dict[str, AxisJudgment] = {}
        blocking: list[str] = []
        cautions: list[str] = []

        for axis in axes:
            judgment = self._evaluate_axis(axis, doc_a, doc_b)
            judgments[axis] = judgment
            match judgment.verdict:
                case AxisVerdict.NONCOMPARABLE:
                    blocking.append(axis)
                case AxisVerdict.NEEDS_CONFIRMATION | AxisVerdict.NOT_REPORTED:
                    cautions.append(axis)
                case _:
                    pass

        if blocking:
            overall = AxisVerdict.NONCOMPARABLE
            allow_pool = False
            summary = (
                f"{doc_a.source_document_id} vs {doc_b.source_document_id}: NONCOMPARABLE on "
                f"{', '.join(blocking)}; quantitative pooling strictly blocked."
            )
        elif cautions:
            overall = AxisVerdict.NEEDS_CONFIRMATION
            allow_pool = False
            summary = (
                f"{doc_a.source_document_id} vs {doc_b.source_document_id}: NEEDS_CONFIRMATION on "
                f"{', '.join(cautions)}; qualitative comparison only until conditions align."
            )
        else:
            overall = AxisVerdict.COMPARABLE
            allow_pool = True
            summary = (
                f"{doc_a.source_document_id} vs {doc_b.source_document_id}: COMPARABLE across all "
                f"{len(axes)} axes; eligible for subset quantitative synthesis."
            )

        return PairAudit(
            doc_a=doc_a.source_document_id,
            doc_b=doc_b.source_document_id,
            overall_verdict=overall,
            allow_quantitative_pooling=allow_pool,
            blocking_axes=blocking,
            caution_axes=cautions,
            axes=judgments,
            summary=summary,
        )

    @staticmethod
    def _pair_anchors(doc_a: PaperRecord, doc_b: PaperRecord, field_name: str) -> list[EvidenceSpan]:
        out: list[EvidenceSpan] = []
        for paper in (doc_a, doc_b):
            cell = paper.fields.get(field_name)
            if cell and cell.anchor:
                out.append(cell.anchor)
        return out

    def _evaluate_axis(self, axis: str, doc_a: PaperRecord, doc_b: PaperRecord) -> AxisJudgment:
        sa, sb = doc_a.signals, doc_b.signals
        ax_def = AXIS_LOOKUP.get(axis)
        univ_dim = ax_def.universal_dimension if ax_def else f"custom_axis_{axis}"

        match axis:
            case "task":
                va, vb = sa.get("task_domain"), sb.get("task_domain")
                anchors = self._pair_anchors(doc_a, doc_b, "research_object")
                if va == vb:
                    return AxisJudgment(axis, univ_dim, AxisVerdict.COMPARABLE, va, vb, f"Both studies address {va}.", anchors)
                return AxisJudgment(axis, univ_dim, AxisVerdict.NONCOMPARABLE, va, vb, f"Distinct research tasks: {va} vs {vb}.", anchors)

            case "metric":
                va, vb = sa.get("metric_family"), sb.get("metric_family")
                anchors = self._pair_anchors(doc_a, doc_b, "evaluation_metric")
                if va == "not_reported" or vb == "not_reported":
                    return AxisJudgment(axis, univ_dim, AxisVerdict.NOT_REPORTED, va, vb, "One or both papers lack a reported primary evaluation metric.", anchors)
                if va == vb:
                    return AxisJudgment(axis, univ_dim, AxisVerdict.COMPARABLE, va, vb, f"Aligned evaluation metric family ({va}).", anchors)
                return AxisJudgment(axis, univ_dim, AxisVerdict.NONCOMPARABLE, va, vb, f"Incommensurable evaluation metrics ({va} vs {vb}); cannot directly pool or rank.", anchors)

            case "units":
                ua, ub = sa.get("metric_unit"), sb.get("metric_unit")
                da, db = sa.get("unit_dimension"), sb.get("unit_dimension")
                anchors = self._pair_anchors(doc_a, doc_b, "evaluation_metric")
                if not ua or not ub:
                    return AxisJudgment(axis, univ_dim, AxisVerdict.NOT_REPORTED, ua, ub, "Unit missing on at least one paper; unit alignment unverified.", anchors)
                if ua.lower() == ub.lower():
                    return AxisJudgment(axis, univ_dim, AxisVerdict.COMPARABLE, ua, ub, f"Identical measurement unit ({ua}).", anchors)
                if da == db and da != "unknown":
                    return AxisJudgment(axis, univ_dim, AxisVerdict.NEEDS_CONFIRMATION, ua, ub, f"Same physical dimension ({da}) but different scales ({ua} vs {ub}); verify exact conversion.", anchors)
                return AxisJudgment(axis, univ_dim, AxisVerdict.NONCOMPARABLE, ua, ub, f"Incompatible physical units/dimensions ({ua} [{da}] vs {ub} [{db}]).", anchors)

            case "material":
                ma, mb = sa.get("material_family"), sb.get("material_family")
                moda, modb = set(sa.get("material_modifiers") or []), set(sb.get("material_modifiers") or [])
                da_txt = f"{' '.join(sorted(moda))} {sa.get('material_display') or ma or 'unreported'}".strip()
                db_txt = f"{' '.join(sorted(modb))} {sb.get('material_display') or mb or 'unreported'}".strip()
                anchors = self._pair_anchors(doc_a, doc_b, "method_setting")
                if not ma or not mb:
                    return AxisJudgment(axis, univ_dim, AxisVerdict.NOT_REPORTED, da_txt, db_txt, "Primary material/system not cleanly identified for one or both studies.", anchors)
                if ma != mb:
                    return AxisJudgment(axis, univ_dim, AxisVerdict.NONCOMPARABLE, da_txt, db_txt, f"Different primary materials/systems ({da_txt} vs {db_txt}).", anchors)
                if moda != modb:
                    return AxisJudgment(axis, univ_dim, AxisVerdict.NEEDS_CONFIRMATION, da_txt, db_txt, f"Same base material ({ma}) but differing phase/morphology modifiers ({da_txt} vs {db_txt}).", anchors)
                return AxisJudgment(axis, univ_dim, AxisVerdict.COMPARABLE, da_txt, db_txt, f"Aligned material composition ({da_txt}).", anchors)

            case "pollutant":
                pa, pb = sa.get("substrate_key"), sb.get("substrate_key")
                da_txt = sa.get("substrate_display") or "not_reported"
                db_txt = sb.get("substrate_display") or "not_reported"
                anchors = self._pair_anchors(doc_a, doc_b, "research_object")
                if not pa and not pb:
                    return AxisJudgment(axis, univ_dim, AxisVerdict.NEEDS_CONFIRMATION, None, None, "No named dye/pollutant/benchmark substrate detected; confirm domain scope.", anchors)
                if not pa or not pb:
                    return AxisJudgment(axis, univ_dim, AxisVerdict.NOT_REPORTED, da_txt if pa else None, db_txt if pb else None, "Target substrate/pollutant reported in only one paper.", anchors)
                if pa == pb:
                    return AxisJudgment(axis, univ_dim, AxisVerdict.COMPARABLE, da_txt, db_txt, f"Identical target substrate/pollutant ({da_txt}).", anchors)
                return AxisJudgment(axis, univ_dim, AxisVerdict.NONCOMPARABLE, da_txt, db_txt, f"Heterogeneous target substrates/dyes ({da_txt} vs {db_txt}); cross-substrate pooling prohibited.", anchors)

            case _:
                return self._evaluate_budget_axis(axis, univ_dim, doc_a, doc_b)

    def _evaluate_budget_axis(self, axis: str, univ_dim: str, doc_a: PaperRecord, doc_b: PaperRecord) -> AxisJudgment:
        sa, sb = doc_a.signals, doc_b.signals
        anchors = self._pair_anchors(doc_a, doc_b, "experimental_condition")
        mismatches: list[str] = []
        gaps: list[str] = []

        if sa.get("irradiation") and sb.get("irradiation"):
            ia, ib = str(sa["irradiation"]).lower(), str(sb["irradiation"]).lower()
            uv_a = "uv" in ia or "365" in ia
            uv_b = "uv" in ib or "365" in ib
            if uv_a != uv_b or (ia != ib and not (uv_a and uv_b)):
                mismatches.append(f"irradiation ({sa['irradiation']} vs {sb['irradiation']})")

        ta, tb = sa.get("temperature_c"), sb.get("temperature_c")
        if ta is not None and tb is not None and abs(ta - tb) > 5.0:
            mismatches.append(f"temperature ({ta}°C vs {tb}°C)")

        pha, phb = sa.get("ph_value"), sb.get("ph_value")
        if pha is not None and phb is not None and abs(pha - phb) > 0.5:
            mismatches.append(f"pH ({pha} vs {phb})")

        da, db = sa.get("duration_min"), sb.get("duration_min")
        if da is not None and db is not None and abs(da - db) > 1.0:
            mismatches.append(f"duration ({da:g} min vs {db:g} min)")

        ca, cb = sa.get("concentration"), sb.get("concentration")
        if ca and cb and ca.lower() != cb.lower():
            mismatches.append(f"concentration ({ca} vs {cb})")

        if sa.get("dosage_omitted") or sb.get("dosage_omitted") or (sa.get("dosage_value") is None) != (sb.get("dosage_value") is None):
            gaps.append("catalyst/material loading missing in at least one study")
        elif sa.get("dosage_value") is not None and sb.get("dosage_value") is not None:
            if sa["dosage_value"] != sb["dosage_value"] or sa.get("dosage_unit") != sb.get("dosage_unit"):
                mismatches.append(f"loading ({sa['dosage_value']} {sa.get('dosage_unit')} vs {sb['dosage_value']} {sb.get('dosage_unit')})")

        if (sa.get("replicate_n") is None) != (sb.get("replicate_n") is None) or (sa.get("replicate_n") is None and sb.get("replicate_n") is None):
            gaps.append("replicate count n not reported in at least one study")

        a_brief = doc_a.fields["experimental_condition"].value
        b_brief = doc_b.fields["experimental_condition"].value
        if mismatches:
            detail = "Experimental protocol/budget divergence: " + "; ".join(mismatches)
            if gaps:
                detail += "; also missing: " + "; ".join(gaps)
            return AxisJudgment(axis, univ_dim, AxisVerdict.NONCOMPARABLE, a_brief, b_brief, detail + ".", anchors)
        if gaps:
            return AxisJudgment(axis, univ_dim, AxisVerdict.NOT_REPORTED, a_brief, b_brief, "Incomplete protocol/statistical envelope: " + "; ".join(gaps) + ".", anchors)
        return AxisJudgment(axis, univ_dim, AxisVerdict.COMPARABLE, a_brief, b_brief, "Aligned experimental protocol, timepoint and replicate basis.", anchors)

    @staticmethod
    def _partition_comparable_subsets(papers: list[PaperRecord], audits: list[PairAudit]) -> list[list[str]]:
        if len(papers) < 2:
            return []
        adj: dict[str, set[str]] = {p.source_document_id: set() for p in papers}
        for audit in audits:
            if audit.allow_quantitative_pooling:
                adj[audit.doc_a].add(audit.doc_b)
                adj[audit.doc_b].add(audit.doc_a)

        visited: set[str] = set()
        subsets: list[list[str]] = []
        for p in papers:
            root = p.source_document_id
            if root in visited or not adj[root]:
                continue
            comp: list[str] = []
            stack = [root]
            visited.add(root)
            while stack:
                cur = stack.pop()
                comp.append(cur)
                for nxt in sorted(adj[cur]):
                    if nxt not in visited:
                        visited.add(nxt)
                        stack.append(nxt)
            comp.sort()
            if len(comp) >= 2 and all(b in adj[a] for a, b in itertools.combinations(comp, 2)):
                subsets.append(comp)
            elif len(comp) >= 2:
                for a, b in itertools.combinations(comp, 2):
                    if b in adj[a]:
                        subsets.append([a, b])
        return subsets

    @staticmethod
    def _build_pooling_registry(
        papers: list[PaperRecord],
        audits: list[PairAudit],
        subsets: list[list[str]],
    ) -> list[PoolingRegistryEntry]:
        subset_lookup: dict[str, str] = {}
        for idx, group in enumerate(subsets, start=1):
            sid = f"SUBSET-{idx:02d}"
            for did in group:
                subset_lookup[did] = sid

        registry: list[PoolingRegistryEntry] = []
        for paper in papers:
            did = paper.source_document_id
            rel_audits = [a for a in audits if did in (a.doc_a, a.doc_b)]
            block_axes = sorted({ax for a in rel_audits for ax in a.blocking_axes})
            caut_axes = sorted({ax for a in rel_audits for ax in a.caution_axes})
            sid = subset_lookup.get(did)
            if sid:
                registry.append(
                    PoolingRegistryEntry(
                        source_document_id=did,
                        disposition="included_in_comparable_subset",
                        subset_id=sid,
                        blocking_axes=block_axes,
                        caution_axes=caut_axes,
                        rationale=f"Passed all 6 comparability axes with peer(s) in {sid}.",
                    )
                )
            elif len(papers) < 2:
                registry.append(
                    PoolingRegistryEntry(
                        source_document_id=did,
                        disposition="single_document_no_pooling",
                        subset_id=None,
                        blocking_axes=[],
                        caution_axes=[],
                        rationale="Single readable document; cross-study quantitative synthesis not applicable.",
                    )
                )
            else:
                reason = (
                    f"Excluded from quantitative pooling due to blocking axes ({', '.join(block_axes)})"
                    if block_axes
                    else f"Held for qualitative comparison pending confirmation on ({', '.join(caut_axes) or 'protocol'})"
                )
                registry.append(
                    PoolingRegistryEntry(
                        source_document_id=did,
                        disposition="excluded_from_quantitative_pooling",
                        subset_id=None,
                        blocking_axes=block_axes,
                        caution_axes=caut_axes,
                        rationale=reason + "; retained separately without pooling.",
                    )
                )
        return registry

    @staticmethod
    def _decide_pooling_policy(
        papers: list[PaperRecord],
        audits: list[PairAudit],
        subsets: list[list[str]],
    ) -> str:
        if len(papers) < 2:
            return "single_document_not_applicable"
        if all(a.allow_quantitative_pooling for a in audits):
            return "full_corpus_comparable"
        if subsets:
            return "comparable_subset_only"
        if any(a.overall_verdict is AxisVerdict.NONCOMPARABLE for a in audits):
            return "blocked_noncomparable_no_pooling"
        return "qualitative_only_needs_confirmation"

    @staticmethod
    def _reconcile_conflicts(papers: list[PaperRecord], audits: list[PairAudit]) -> list[ConflictItem]:
        by_id = {p.source_document_id: p for p in papers}
        conflicts: list[ConflictItem] = []

        for idx, audit in enumerate(audits, start=1):
            pa, pb = by_id[audit.doc_a], by_id[audit.doc_b]
            anchors: list[EvidenceSpan] = []
            for p in (pa, pb):
                for fname in ("evaluation_metric", "experimental_condition"):
                    cell = p.fields.get(fname)
                    if cell and cell.anchor:
                        anchors.append(cell.anchor)
                        break

            positions = {
                audit.doc_a: {
                    "metric": pa.fields["evaluation_metric"].value,
                    "unit": pa.fields["evaluation_metric"].unit,
                    "condition": pa.fields["experimental_condition"].value,
                },
                audit.doc_b: {
                    "metric": pb.fields["evaluation_metric"].value,
                    "unit": pb.fields["evaluation_metric"].unit,
                    "condition": pb.fields["experimental_condition"].value,
                },
            }

            blocking = set(audit.blocking_axes)
            if blocking & {"metric", "units"}:
                cat = ConflictCategory.METRIC_UNIT_INCOMMENSURABILITY
                sev = "high"
                expl = (
                    f"Reported outcomes cannot be directly compared or pooled due to incompatible metrics/units "
                    f"({', '.join(sorted(blocking))}); differences reflect estimator/scale mismatch rather than true performance ranking."
                )
            elif blocking & {"pollutant", "material"}:
                cat = ConflictCategory.SAMPLE_MATERIAL_HETEROGENEITY
                sev = "high"
                expl = (
                    f"Studies evaluate distinct materials or target substrates ({', '.join(sorted(blocking))}); "
                    f"apparent performance differences are confounded by substrate/material heterogeneity."
                )
            elif blocking & {"task", "budget"}:
                cat = ConflictCategory.METHODOLOGICAL_CONDITION_GAP
                sev = "medium"
                expl = (
                    f"Studies diverge in task or experimental protocol/budget ({', '.join(sorted(blocking))}); "
                    f"outcomes must be interpreted strictly within each paper's stated operating envelope."
                )
            elif audit.caution_axes:
                cat = ConflictCategory.UNREPORTED_PARAMETER_CONFOUNDING
                sev = "medium"
                expl = (
                    f"Key parameters are unreported or require confirmation on {', '.join(audit.caution_axes)}; "
                    f"quantitative equivalence cannot be asserted without the missing conditions."
                )
            else:
                num_a = pa.signals.get("metric_numeric")
                num_b = pb.signals.get("metric_numeric")
                if num_a is not None and num_b is not None and abs(num_a - num_b) > max(abs(num_a), abs(num_b), 1.0) * 0.15:
                    cat = ConflictCategory.UNRESOLVED_EMPIRICAL_CONTRADICTION
                    sev = "high"
                    expl = (
                        f"All 6 comparability axes align yet quantitative outcomes diverge substantially "
                        f"({num_a} vs {num_b}); retained as an unresolved empirical discrepancy with both source anchors."
                    )
                else:
                    cat = ConflictCategory.CONSISTENT
                    sev = "low"
                    expl = "Studies align across all 6 comparability axes with consistent empirical direction."

            conflicts.append(
                ConflictItem(
                    conflict_id=f"CONF-{idx:02d}",
                    documents=[audit.doc_a, audit.doc_b],
                    category=cat,
                    severity=sev,
                    explanation=expl,
                    divergent_axes=audit.blocking_axes + audit.caution_axes,
                    doc_positions=positions,
                    anchors=anchors,
                )
            )
        return conflicts

    @staticmethod
    def _build_evidence_cards(papers: list[PaperRecord]) -> list[EvidenceCardItem]:
        cards: list[EvidenceCardItem] = []
        for idx, paper in enumerate(papers, start=1):
            gaps = [
                f"{fname}: {cell.note or 'not_reported'}"
                for fname, cell in paper.fields.items()
                if cell.reporting_state is ReportingState.NOT_REPORTED
            ]
            for stmt in paper.unreported_statements:
                q = stmt.get("verbatim_quote", "")
                if q and q not in gaps:
                    gaps.append(q[:160])
            seen_exact: set[tuple[str, str, str]] = set()
            seen_pids: set[str] = set()
            primary_distinct_pid: list[EvidenceSpan] = []
            secondary_distinct_quote: list[EvidenceSpan] = []
            field_order = (
                "evaluation_metric",
                "experimental_condition",
                "method_setting",
                "data_source",
                "limitation",
                "main_conclusion",
                "research_object",
            )
            for fname in field_order:
                cell = paper.fields.get(fname)
                if cell is None or cell.anchor is None:
                    continue
                sp = cell.anchor
                exact_key = (sp.source_document_id, sp.paragraph_id, " ".join(sp.verbatim_quote.lower().split()))
                if exact_key in seen_exact:
                    continue
                seen_exact.add(exact_key)
                if sp.paragraph_id not in seen_pids:
                    seen_pids.add(sp.paragraph_id)
                    primary_distinct_pid.append(sp)
                else:
                    secondary_distinct_quote.append(sp)
            anchors = (primary_distinct_pid + secondary_distinct_quote)[:3]
            cards.append(
                EvidenceCardItem(
                    card_id=f"CARD-{idx:02d}",
                    source_document_id=paper.source_document_id,
                    topic=paper.title or paper.filename,
                    claim=str(paper.fields["main_conclusion"].value or "not_reported"),
                    conditions={
                        "material": paper.signals.get("material_display") or None,
                        "substrate": paper.signals.get("substrate_display") or None,
                        "condition": paper.fields["experimental_condition"].value,
                        "metric": paper.fields["evaluation_metric"].value,
                        "unit": paper.fields["evaluation_metric"].unit,
                        "replicate_n": paper.signals.get("replicate_n"),
                    },
                    reporting_gaps=gaps[:6],
                    anchors=anchors,
                )
            )
        return cards

    @staticmethod
    def _collect_matrix_uncertainties(
        corpus: LoadedCorpus,
        papers: list[PaperRecord],
        audits: list[PairAudit],
    ) -> list[UncertaintyNote]:
        notes: list[UncertaintyNote] = []

        if len(papers) == 1:
            only_id = papers[0].source_document_id
            notes.append(
                UncertaintyNote(
                    kind="single_document_scope_boundary",
                    item=only_id,
                    detail=f"Only one source document ({only_id}) was provided; cross-document comparison and quantitative pooling across studies are not applicable.",
                    resolution="Delivered verbatim-anchored single-document extraction while explicitly recording multi-study comparison boundary.",
                    documents=[only_id],
                )
            )

        if not corpus.attached_aux_files:
            for paper in papers:
                raw = corpus.raw_text_by_doc.get(paper.source_document_id, "")
                refs_found = sorted({m.group(0).strip() for m in VISUAL_REF_RX.finditer(raw)})
                if refs_found:
                    label = ", ".join(refs_found[:6])
                    notes.append(
                        UncertaintyNote(
                            kind="unattached_visual_or_table_reference",
                            item=label,
                            detail=f"{paper.source_document_id} cites {label}, but no attached figure image or tabular file was supplied for direct inspection.",
                            resolution="Retained text-layer claims with verbatim anchors; unattached plot/table contents marked unverified.",
                            documents=[paper.source_document_id],
                        )
                    )

        for paper in papers:
            for stmt in paper.unreported_statements:
                topic = str(stmt.get("topic") or "unreported_condition")
                quote = str(stmt.get("verbatim_quote") or "")
                pid = str(stmt.get("paragraph_id") or "")
                notes.append(
                    UncertaintyNote(
                        kind="explicit_not_reported_condition",
                        item=f"{paper.source_document_id}: {topic}",
                        detail=f"Explicitly omitted/not reported in {paper.source_document_id} ({pid}): \"{cut_word_boundary(quote, 150)}\"",
                        resolution="Retained as null / not_reported without zero-filling or estimation.",
                        documents=[paper.source_document_id],
                    )
                )
            missing_fields = [
                fname for fname, cell in paper.fields.items() if cell.reporting_state is ReportingState.NOT_REPORTED
            ]
            if missing_fields:
                notes.append(
                    UncertaintyNote(
                        kind="not_reported_fields",
                        item=paper.source_document_id,
                        detail=f"Unreported common fields in {paper.source_document_id}: {', '.join(missing_fields)}",
                        resolution="Preserved as reporting_state='not_reported' with value=null (never zero-filled)",
                        documents=[paper.source_document_id],
                    )
                )

        if papers:
            missing_env: list[str] = []
            if all(p.signals.get("ph_value") is None for p in papers):
                if any(p.signals.get("task_domain") in ("photocatalytic_pollutant_degradation", "adsorption_removal") for p in papers):
                    missing_env.append("solution pH")
            if all(p.signals.get("temperature_c") is None for p in papers):
                missing_env.append("operating temperature")
            if missing_env:
                notes.append(
                    UncertaintyNote(
                        kind="implicit_unreported_conditions",
                        item=", ".join(missing_env),
                        detail=f"Supplied document(s) do not report {', '.join(missing_env)}, limiting full protocol equivalence verification.",
                        resolution="Recorded as implicit experimental boundaries without assuming standard defaults.",
                        documents=[p.source_document_id for p in papers],
                    )
                )

        for audit in audits:
            if not audit.allow_quantitative_pooling:
                notes.append(
                    UncertaintyNote(
                        kind="comparability_gate_block",
                        item=f"{audit.doc_a} vs {audit.doc_b}",
                        detail=audit.summary,
                        resolution="Retained side-by-side without quantitative pooling",
                        documents=[audit.doc_a, audit.doc_b],
                    )
                )
        return notes

    @staticmethod
    def _is_multi_doc_required(corpus: LoadedCorpus) -> bool:
        wo_docs = None
        if isinstance(corpus.workorder_data, dict):
            for key in ("documents", "papers", "corpus", "sources", "input_documents"):
                if isinstance(corpus.workorder_data.get(key), list):
                    wo_docs = corpus.workorder_data.get(key)
                    break
        if isinstance(wo_docs, list) and len(wo_docs) >= 2:
            return True
        if corpus.workorder_path is not None:
            return True
        combined_inst = f"{corpus.case_data.get('task_instruction', '')}\n{corpus.task_text}"
        return bool(MULTI_DOC_CUE_RX.search(combined_inst))

    @staticmethod
    def _determine_status(
        corpus: LoadedCorpus,
        papers: list[PaperRecord],
        multi_doc_required: bool,
    ) -> tuple[RunStatus, str]:
        if corpus.case_missing:
            return RunStatus.INPUT_ERROR, "case.json missing or unreadable under input path"
        if corpus.case_empty and not papers:
            return RunStatus.INSUFFICIENT_EVIDENCE, "case.json is empty and no readable corpus documents were supplied"
        if not papers:
            return RunStatus.INSUFFICIENT_EVIDENCE, "no readable corpus documents found (missing files or scanned PDFs without text layer)"
        if len(papers) == 1 and multi_doc_required:
            return (
                RunStatus.INSUFFICIENT_EVIDENCE,
                f"only 1 readable document ({papers[0].source_document_id}) available; single-paper summary cannot satisfy multi-document comparison",
            )
        if len(papers) == 1:
            return (
                RunStatus.ANSWERED,
                f"single-document demo/reading input ({papers[0].source_document_id}) extracted with verbatim anchors; cross-document pooling marked not applicable",
            )
        missing_wo = [m.source_document_id for m in corpus.manifest if m.declared_in_workorder and not m.readable]
        if missing_wo:
            return (
                RunStatus.PARTIAL,
                f"analyzed {len(papers)} readable papers, but {len(missing_wo)} workorder document(s) unreadable/missing ({', '.join(missing_wo)})",
            )
        return (
            RunStatus.ANSWERED,
            f"completed 7-field extraction, 6-axis comparability precheck and conflict reconciliation across {len(papers)} documents",
        )

    @staticmethod
    def _compose_executive_summary(
        papers: list[PaperRecord],
        audits: list[PairAudit],
        subsets: list[list[str]],
        pooling_decision: str,
        status_reason: str,
    ) -> str:
        if len(papers) < 2:
            return status_reason
        blocked = sum(1 for a in audits if a.overall_verdict is AxisVerdict.NONCOMPARABLE)
        comparable = sum(1 for a in audits if a.allow_quantitative_pooling)
        return (
            f"Compared {len(papers)} documents ({len(audits)} pairs): {comparable} fully comparable pair(s), "
            f"{blocked} noncomparable pair(s), {len(subsets)} poolable subset(s); policy={pooling_decision}."
        )
