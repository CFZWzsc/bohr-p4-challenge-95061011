"""Deterministic 7-field extraction, 6-axis comparability pre-check, conflict attribution, and quote verification."""

from __future__ import annotations

import itertools
import re
from typing import Any

from .la4_types import (
    AXIS_KEYS,
    COMMON_FIELD_ORDER,
    HarvestSnapshot,
    PassageSpan,
    SourcePaper,
    VERDICT_CONDITIONAL,
    VERDICT_DIRECT,
    VERDICT_NONCOMP,
    cell_locator_dict,
    norm_match_text,
    slice_verbatim,
    squeeze_spaces,
)

_POLLUTANT_RX: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:methylene\s+blue|mb)\b", re.I), "Methylene Blue (MB)"),
    (re.compile(r"\b(?:rhodamine\s*b|rh-?b)\b", re.I), "Rhodamine B (RhB)"),
    (re.compile(r"\b(?:methyl\s+orange|mo)\b", re.I), "Methyl Orange (MO)"),
    (re.compile(r"\b(?:tetracycline|tc)\b", re.I), "Tetracycline (TC)"),
    (re.compile(r"\b(?:bisphenol\s*a|bpa)\b", re.I), "Bisphenol A (BPA)"),
    (re.compile(r"\b(?:cr\s*\(\s*vi\s*\)|chromium\s*\(\s*vi\s*\))\b", re.I), "Cr(VI)"),
    (re.compile(r"\b(?:ciprofloxacin|cip)\b", re.I), "Ciprofloxacin (CIP)"),
    (re.compile(r"\bcongo\s+red\b", re.I), "Congo Red (CR)"),
    (re.compile(r"\b(?:acid\s+orange\s*7|ao7)\b", re.I), "Acid Orange 7 (AO7)"),
    (re.compile(r"\bphenol\b", re.I), "Phenol"),
    (re.compile(r"\b(?:ethylene|c2h4)\b", re.I), "CO2-to-C2H4"),
    (re.compile(r"\b(?:formate|formic\s+acid|hcooh)\b", re.I), "CO2-to-HCOOH"),
    (re.compile(r"\b(?:co\s+production|fe_?co|carbon\s+monoxide|co\s+faradaic|co\s+selectivity)\b", re.I), "CO2-to-CO"),
    (re.compile(r"\b(?:imagenet|cifar-?100|cifar-?10|mnli|squad|mmlu|glue|gsm8k|humaneval)\b", re.I), ""),
    (re.compile(r"\b(?:li-?ion|na-?ion|zn-?ion|all-solid-state|solid-state\s+electrolyte)\b", re.I), ""),
)

_MATERIAL_RX: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:ag[- ]?(?:modified|doped|loaded)?\s*)?(?:anatase|rutile|mesoporous|brookite|p25)?\s*tio2\b", re.I), ""),
    (re.compile(r"\b(?:g-?c3n4|graphitic\s+carbon\s+nitride)\b", re.I), "g-C3N4"),
    (re.compile(r"\b(?:zno|bivo4|wo3|fe2o3|cds|mos2)\b", re.I), ""),
    (re.compile(r"\b(?:oxide-derived\s+cu|od-?cu|cu[- ]?nanocube|copper\s+nanocube|cu\s+catalyst)\b", re.I), ""),
    (re.compile(r"\b(?:ag[- ]?nanoparticle|silver\s+nanoparticle|ag\s+catalyst)\b", re.I), ""),
    (re.compile(r"\b(?:llzo(?:[- ]?peo)?|latp(?:[- ]?pvdf)?|lgps|lpscl)\b", re.I), ""),
    (re.compile(r"\b(?:lifepo4|lfp|nmc\d{3}|ncm\d{3}|graphite|si/c|silicon[- ]carbon)\b", re.I), ""),
    (re.compile(r"\b(?:zif-?8|mof-?\d+|uio-?66|pt/c|ru/al2o3|pd/c|zeolite|graphene|cnt|biochar)\b", re.I), ""),
)

_TASK_RX: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"\b(?:photocatal\w*|photolysis|dye\s+degradation|dye\s+removal|"
            r"(?:methylene\s+blue|rhodamine\s*b|methyl\s+orange|mb|rhb|mo|congo\s+red|bisphenol\s*a|tetracycline)\s+(?:degradation|removal))\b",
            re.I,
        ),
        "photocatalytic_degradation",
    ),
    (re.compile(r"\b(?:co2rr|co2\s+(?:electro)?reduction|electrochemical\s+co2)\b", re.I), "electrochemical_co2_reduction"),
    (re.compile(r"\b(?:solid[- ]state\s+electrolyte|ionic\s+conductivity|area\s+specific\s+resistance)\b", re.I), "solid_electrolyte_transport"),
    (
        re.compile(
            r"\b(?:cycling\s+stability|capacity\s+retention|discharge\s+capacity|coulombic\s+efficiency|"
            r"retained\s+[\d.]+\s*%[^.\n]{0,40}capacity|capacity[^.\n]{0,40}\d+\s*cycles)\b",
            re.I,
        ),
        "electrochemical_energy_storage",
    ),
    (re.compile(r"\b(?:adsorption\s+capacity|langmuir|freundlich)\b", re.I), "adsorption_removal"),
    (re.compile(r"\b(?:hydrogen\s+evolution|her|oxygen\s+evolution|oer)\b", re.I), "water_splitting_electrocatalysis"),
    (re.compile(r"\b(?:classification|question\s+answering|translation|summarization|benchmark)\b", re.I), "ml_benchmark_evaluation"),
    (re.compile(r"\b(?:ic50|ec50|hazard\s+ratio|odds\s+ratio|clinical\s+trial|cohort)\b", re.I), "biomedical_cohort_study"),
)

_PHOTO_ACT_RX = re.compile(r"\b(?:degradation|removal|photodecomposition)\b", re.I)
_PHOTO_DRV_RX = re.compile(r"\b(?:irradiat\w*|uv-?[abc]|xe\s+lamp|visible\s+light|solar|tio2|g-c3n4|zno|bivo4|photocatal\w*|photolysis)\b", re.I)

_UNIT_DIMENSIONS: dict[str, str] = {
    "%": "percent",
    "pct": "percent",
    "percent": "percent",
    "wt%": "weight_percent",
    "min^-1": "rate_first_order",
    "min-1": "rate_first_order",
    "1/min": "rate_first_order",
    "s^-1": "rate_first_order",
    "s-1": "rate_first_order",
    "h^-1": "rate_first_order",
    "h-1": "rate_first_order",
    "mg/g": "adsorption_capacity",
    "mgg^-1": "adsorption_capacity",
    "mmol/g": "molar_capacity",
    "umol/g/h": "yield_rate",
    "mmol/g/h": "yield_rate",
    "s/cm": "ionic_conductivity",
    "ms/cm": "ionic_conductivity",
    "ohm*cm^2": "area_impedance",
    "ohm\u00b7cm^2": "area_impedance",
    "ohmcm^2": "area_impedance",
    "ohmcm2": "area_impedance",
    "mah/g": "specific_capacity",
    "ma/cm2": "current_density",
    "ma/cm^2": "current_density",
    "macm^-2": "current_density",
    "a/g": "mass_current_rate",
    "f1": "classification_score",
    "auc": "classification_score",
    "accuracy": "classification_score",
    "rmse": "error_metric",
    "mae": "error_metric",
    "bleu": "generation_score",
    "rouge": "generation_score",
    "nm": "concentration_molar",
    "um": "concentration_molar",
    "\u00b5m": "concentration_molar",
    "mm": "concentration_molar",
}

_METRIC_MEASURE_RX = re.compile(
    r"(?P<val>[-+]?\d+(?:\.\d+)?)\s*"
    r"(?P<unit>%|wt%|min\^-1|min-1|1/min|h\^-1|h-1|s\^-1|s-1|mA/cm\^2|mA/cm2|mA\s*cm\^-2|"
    r"mAh/g|A/g|S/cm|mS/cm|ohm[\u00b7*\s]?cm\^?2|mg/g|mmol/g|umol/g/h|mmol/g/h|mg/cm2|mg/cm\^2)",
    re.I,
)

_OMIT_RX = re.compile(
    r"(?:\b(?:not\s+reported|was\s+not\s+reported|were\s+not\s+reported|unreported|omitted|not\s+stated|not\s+provided|not\s+measured|not\s+specified)\b"
    r"|\u672a\u62a5\u544a|\u672a\u7ed9\u51fa|\u672a\u63d0\u53ca|\u672a\u8bf4\u660e|\u672a\u63d0\u4f9b|\u672a\u6d4b\u5b9a|\u7701\u7565)",
    re.I,
)

_BUDGET_RX: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("duration", re.compile(r"\b(\d+(?:\.\d+)?\s*(?:min|h|hr|hours|days|cycles))\b", re.I)),
    ("loading", re.compile(r"\b(\d+(?:\.\d+)?\s*(?:g/L|mg/mL|mg/cm2|mg/cm\^2|wt%))\b", re.I)),
    ("conc", re.compile(r"\b(\d+(?:\.\d+)?\s*(?:mg/L|ppm|mM|M\s+(?:KHCO3|KOH|NaHCO3|H2SO4|Na2SO4)))\b", re.I)),
    ("temp", re.compile(r"([-+]?\d+(?:\.\d+)?\s*(?:\u00b0C|\u2103|K\b))")),
    ("light", re.compile(r"\b((?:\d{3}\s*nm\s*)?(?:UV-?[ABC]|visible\s+Xe\s+lamp|Xe\s+lamp|solar\s+simulator|AM\s*1\.5G))\b", re.I)),
    ("potential", re.compile(r"([-+]?\d+(?:\.\d+)?\s*V\s*(?:vs\.?\s*(?:RHE|Ag/AgCl|SHE|Li/Li\+))?)", re.I)),
    ("replicates", re.compile(r"\b(n\s*=\s*\d+(?:\s*(?:batches|replicates|trials|samples))?|(?:repeated|triplicate)\s*(?:three|3)\s*times)\b", re.I)),
)

_SUBPARAM_RX: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("dark_adsorption_duration", re.compile(r"\bdark\s+adsorption(?:\s+equilibrium)?(?:\s+duration)?\b", re.I)),
    ("catalyst_loading", re.compile(r"\bcatalyst\s+(?:loading|dosage)\b", re.I)),
    ("replicate_count", re.compile(r"\breplicate\s+count\b|\breplicates?\b", re.I)),
    ("percent_removal_60min", re.compile(r"\b(?:60\s*min\s+)?(?:overall\s+)?percent\s+removal\b", re.I)),
    ("stability_duration", re.compile(r"\bstability\s+duration\b|\bcycling\s+stability\b", re.I)),
    ("reaction_temperature", re.compile(r"\b(?:reaction\s+)?temperature\b", re.I)),
    ("solution_ph", re.compile(r"\b(?:solution\s+)?ph\b", re.I)),
)

_STAT_RX = re.compile(r"\b(mean|median|std|sd|sem|ci|p\s*[<=>]\s*[\d.]+|r2|r\^2|n\s*=\s*\d+|IC50|EC50|HR|OR|RR)\b", re.I)
_COND_RX = re.compile(r"\b(?:at|under|in|after|for|with|within)\s+[^,.;\n]{3,65}", re.I)
_LIMIT_RX = re.compile(
    r"(?:\b(?:limit\w*|drawback|leaching|recombination|degrad\w*\s+over|instability|omitted|not\s+reported|unreported|shortcoming|challenge|constraint)\b"
    r"|\u5c40\u9650|\u4e0d\u8db3|\u9650\u5236|\u672a\u62a5\u544a|\u7701\u7565|\u8870\u51cf|\u7a33\u5b9a\u6027)",
    re.I,
)
_FINDING_RX = re.compile(
    r"(?:\b(?:achiev\w*|reach\w*|retain\w*|yield\w*|deliver\w*|show\w*|demonstrat\w*|exhibit\w*|outperform\w*|finding|result|conclusion)\b"
    r"|\u8fbe\u5230|\u5b9e\u73b0|\u4fdd\u7559|\u8868\u660e|\u7ed3\u8bba|\u7ed3\u679c)",
    re.I,
)
_FIG_REF_RX = re.compile(r"\b(?:Fig(?:ure)?|Table|Eq(?:uation)?|\u56fe|\u8868)\s*\.?\s*[A-Z]?\d+(?:\.\d+)?", re.I)


def unit_dimension(unit_text: str) -> str:
    key = squeeze_spaces(unit_text).lower().replace(" ", "")
    return _UNIT_DIMENSIONS.get(key, key or "not_reported")


def material_root_family(mat_text: str) -> str:
    low = squeeze_spaces(mat_text).lower()
    if not low or low == "not_reported":
        return "not_reported"
    for root in ("tio2", "g-c3n4", "zno", "bivo4", "llzo", "latp", "lifepo4", "nmc", "cu", "ag", "pt", "zif-8", "graphite"):
        if re.search(rf"\b{re.escape(root)}\b", low) or root in low:
            return root
    return low


def _detect_axis(axis: str, full_text: str) -> str:
    if axis == "task":
        for pat, label in _TASK_RX:
            if pat.search(full_text):
                return label
        if _PHOTO_ACT_RX.search(full_text) and _PHOTO_DRV_RX.search(full_text):
            return "photocatalytic_degradation"
        return "not_reported"
    if axis == "pollutant":
        for pat, label in _POLLUTANT_RX:
            hit = pat.search(full_text)
            if hit:
                return label or hit.group(0).strip()
        return "not_reported"
    if axis == "material":
        for pat, label in _MATERIAL_RX:
            hit = pat.search(full_text)
            if hit:
                return label or squeeze_spaces(hit.group(0))
        return "not_reported"
    if axis == "metric":
        low = full_text.lower()
        metric_checks: tuple[tuple[bool, str], ...] = (
            (any(w in low for w in ("faradaic efficiency", "fe_co", "fe_c2h4", "fe(", "fe ")), "faradaic_efficiency"),
            (any(w in low for w in ("rate constant", "pseudo-first-order", "k_app", "kapp")) or bool(re.search(r"min\^-1|min-1|1/min|s\^-1", low)), "pseudo_first_order_rate_constant"),
            (any(w in low for w in ("degradation efficiency", "removal efficiency", "% removal", "mb degradation", "dye removal")), "degradation_efficiency_percent"),
            (any(w in low for w in ("capacity retention", "retained")) and "%" in low, "capacity_retention_percent"),
            ("ionic conductivity" in low or "s/cm" in low, "ionic_conductivity"),
            ("area specific resistance" in low or "impedance" in low or "ohm" in low, "area_specific_resistance"),
            ("specific capacity" in low or "mah/g" in low, "specific_capacity"),
            ("current density" in low or "ma/cm" in low, "current_density"),
        )
        for cond, name in metric_checks:
            if cond:
                return name
        ml_hit = re.search(r"\b(f1|accuracy|auc|bleu|rouge|rmse|mae)\b", low)
        if ml_hit:
            return ml_hit.group(1)
        return "percentage_metric" if "%" in low else "not_reported"
    if axis == "unit":
        hit = _METRIC_MEASURE_RX.search(full_text)
        return hit.group("unit").strip() if hit else "not_reported"
    if axis == "budget":
        bits = [f"{tag}={squeeze_spaces(m.group(1))}" for tag, rx in _BUDGET_RX for m in [rx.search(full_text)] if m]
        return "; ".join(bits) if bits else "not_reported"
    return "not_reported"


def _is_heading_line(span: PassageSpan) -> bool:
    s = span.body.strip()
    return "\n" not in s and bool(re.match(r"^#{1,6}\s+\S", s))


def _pick_passage_for_axis(passages: tuple[PassageSpan, ...], axis: str, val: str) -> PassageSpan | None:
    if not passages:
        return None
    body_only = [p for p in passages if not _is_heading_line(p)]
    toks = [t for t in re.findall(r"[a-z0-9]{2,}", val.lower()) if t not in {"not", "reported"}]
    best_p: PassageSpan | None = None
    best_sc = -999
    for p in passages:
        low = p.body.lower()
        sc = sum(1 for t in toks if t in low)
        if axis == "task":
            sc += sum(6 for rx, lbl in _TASK_RX if lbl == val and rx.search(p.body))
            if val == "photocatalytic_degradation" and (_PHOTO_ACT_RX.search(p.body) or _PHOTO_DRV_RX.search(p.body)):
                sc += 4
            if re.search(r"\b(?:setup|protocol|irradiated|dispersed|tested|cycles|electrolyte|measured)\b", p.body, re.I):
                sc += 2
        elif axis in {"metric", "unit"} and _METRIC_MEASURE_RX.search(p.body):
            sc += 3
        if body_only and _is_heading_line(p):
            sc -= 4
        if sc > best_sc:
            best_sc = sc
            best_p = p
    return best_p if (best_p is not None and best_sc > 0) else (body_only[0] if body_only else passages[0])


def find_omitted_subparams(paper: SourcePaper) -> list[dict[str, str]]:
    hits: list[dict[str, str]] = []
    seen: set[str] = set()
    for p in paper.passages:
        for clause in re.split(r"(?<=[.;!?\u3002\uff1b\uff01\uff1f])\s+|;\s*", p.body):
            if not _OMIT_RX.search(clause):
                continue
            named = False
            for pname, rx in _SUBPARAM_RX:
                if rx.search(clause) and pname not in seen:
                    seen.add(pname)
                    named = True
                    hits.append({
                        "source_document_id": paper.source_document_id,
                        "parameter": pname,
                        "paragraph_id": p.paragraph_id,
                        "quote": slice_verbatim(clause, 300),
                    })
            if not named:
                subj = re.search(
                    r"([A-Za-z][A-Za-z0-9\s\-/%]{2,45}?)\s+(?:was|were)\s+(?:not\s+reported|omitted|not\s+stated|unreported)",
                    clause,
                    re.I,
                )
                if subj:
                    slug = re.sub(r"[^a-z0-9]+", "_", subj.group(1).strip().lower()).strip("_")
                    if slug and slug not in seen:
                        seen.add(slug)
                        hits.append({
                            "source_document_id": paper.source_document_id,
                            "parameter": slug,
                            "paragraph_id": p.paragraph_id,
                            "quote": slice_verbatim(clause, 300),
                        })
    return hits


def _make_cell(
    field_name: str,
    state: str,
    value: Any,
    doc_id: str,
    paragraph_id: str = "",
    quote: str = "",
    unit: str = "",
    statistic: str = "",
    condition: str = "",
    table_locator: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cell: dict[str, Any] = {
        "field": field_name,
        "reporting_state": state,
        "value": value if state in {"reported", "ambiguous"} else None,
        "unit": unit,
        "statistic": statistic,
        "condition": condition,
        "source_document_id": doc_id,
        "paragraph_id": paragraph_id,
        "verbatim_quote": slice_verbatim(quote, 340) if quote else "",
    }
    if table_locator:
        cell["table_locator"] = table_locator
    return cell


def _find_unreported_cue(paper: SourcePaper, field_name: str, cues: tuple[str, ...]) -> dict[str, Any]:
    for p in paper.passages:
        low = p.body.lower()
        if _OMIT_RX.search(p.body) and any(c in low for c in cues):
            return _make_cell(field_name, "not_reported", None, paper.source_document_id, p.paragraph_id, p.body, condition="explicitly_not_reported_in_source")
    return _make_cell(field_name, "not_reported", None, paper.source_document_id)


def _find_table_ref(paper: SourcePaper, num_tok: str) -> dict[str, Any] | None:
    for tbl in paper.tables:
        for cell in tbl.cells:
            if cell.col_idx > 0 and num_tok in cell.text:
                return cell_locator_dict(cell)
    return None


def _extract_field_cell(paper: SourcePaper, fname: str, axes: dict[str, str], omitted_subs: list[dict[str, str]]) -> dict[str, Any]:
    ps = paper.passages
    did = paper.source_document_id
    if not ps:
        return _make_cell(fname, "not_reported", None, did)

    if fname == "object_or_material":
        val = axes["material"]
        if val == "not_reported":
            return _find_unreported_cue(paper, fname, ("material", "catalyst", "electrode", "scaffold", "\u6750\u6599", "\u50ac\u5316\u5242"))
        p = _pick_passage_for_axis(ps, "material", val) or ps[0]
        return _make_cell(fname, "reported", val, did, p.paragraph_id, p.body)

    if fname == "pollutant_or_target":
        val = axes["pollutant"]
        if val == "not_reported":
            return _find_unreported_cue(paper, fname, ("pollutant", "dye", "target", "dataset", "substrate", "\u6c61\u67d3\u7269", "\u67d3\u6599", "\u6570\u636e\u96c6"))
        p = _pick_passage_for_axis(ps, "pollutant", val) or ps[0]
        return _make_cell(fname, "reported", val, did, p.paragraph_id, p.body)

    if fname == "dataset_or_sample":
        for p in ps:
            if _OMIT_RX.search(p.body) and re.search(r"\b(replicate|sample|batch|n\s*=|dataset|count)\b", p.body, re.I):
                if not re.search(r"\bn\s*=\s*\d+", p.body, re.I):
                    chosen_cl = p.body
                    for cl in re.split(r";\s*|(?<=[.!?\u3002\uff01\uff1f])\s+", p.body):
                        if _OMIT_RX.search(cl) and re.search(r"\b(replicate|sample|batch|dataset|count)\b", cl, re.I):
                            chosen_cl = cl.strip()
                            break
                    cond = "replicate_count_not_reported" if re.search(r"\breplicate", chosen_cl, re.I) else "sample_size_not_reported"
                    return _make_cell(fname, "not_reported", None, did, p.paragraph_id, chosen_cl, condition=cond)
            rep = re.search(r"\b(n\s*=\s*\d+(?:\s*(?:batches|replicates|trials|samples))?|repeated\s+(?:three|3|\d+)\s+times|triplicate)\b", p.body, re.I)
            if rep:
                return _make_cell(fname, "reported", rep.group(1), did, p.paragraph_id, p.body, unit="replicates", statistic=rep.group(1))
        return _find_unreported_cue(paper, fname, ("sample", "replicate", "batch", "dataset", "\u6837\u672c", "\u5e73\u884c"))

    if fname == "method_and_protocol":
        val = axes["task"]
        setup_rx = re.compile(
            r"\b(?:experimental\s+setup|dispersed\s+in|tested\s+in|irradiated|irradiation|protocol|method|lamp|reactor|electrolyzer|flow\s+cell|synthesized)\b",
            re.I,
        )
        p = None
        best_sc = 0
        for cand in ps:
            if _is_heading_line(cand):
                continue
            sc = len(setup_rx.findall(cand.body)) * 4
            if re.search(r"\bexperimental\s+setup\b", cand.body, re.I):
                sc += 6
            if re.match(r"^\s*main\s+finding\b", cand.body, re.I):
                sc -= 6
            if sc > best_sc:
                best_sc = sc
                p = cand
        if p is None and val != "not_reported":
            p = _pick_passage_for_axis(ps, "task", val)
        if p is None:
            p = next((c for c in ps if not _is_heading_line(c) and re.search(r"\b(setup|tested|measured|evaluated|cell)\b", c.body, re.I)), None)
        if p is None:
            return _make_cell(fname, "not_reported", None, did)
        summary = val if val != "not_reported" else slice_verbatim(p.body, 100)
        return _make_cell(fname, "reported", summary, did, p.paragraph_id, p.body)

    if fname == "experimental_conditions_and_budget":
        budget = axes["budget"]
        omit_p = next(
            (p for p in ps if _OMIT_RX.search(p.body) and re.search(r"\b(loading|dosage|catalyst|duration|temperature|ph|pressure|adsorption|stability|replicate)\b", p.body, re.I)),
            None,
        )
        if budget == "not_reported":
            if omit_p is not None:
                return _make_cell(fname, "not_reported", None, did, omit_p.paragraph_id, omit_p.body, condition="explicitly_omitted")
            return _make_cell(fname, "not_reported", None, did)
        p = _pick_passage_for_axis(ps, "budget", budget) or ps[0]
        if omit_p is not None:
            sub_tags = ", ".join(s["parameter"] for s in omitted_subs[:4]) or "unspecified_subparameter"
            return _make_cell(fname, "ambiguous", budget, did, p.paragraph_id, p.body, condition=f"partial_conditions_omitted:{sub_tags}")
        return _make_cell(fname, "reported", budget, did, p.paragraph_id, p.body)

    if fname == "metric_and_units":
        chosen_hit: tuple[PassageSpan, str, str] | None = None
        for p in ps:
            m = _METRIC_MEASURE_RX.search(p.body)
            if m:
                if _FINDING_RX.search(p.body) or chosen_hit is None:
                    chosen_hit = (p, m.group("val"), m.group("unit"))
                    if _FINDING_RX.search(p.body):
                        break
        if chosen_hit is None:
            return _find_unreported_cue(paper, fname, ("metric", "efficiency", "rate", "capacity", "indicator", "\u6307\u6807"))
        p, v_s, u_s = chosen_hit
        st_m = _STAT_RX.search(p.body)
        cd_m = _COND_RX.search(p.body)
        return _make_cell(
            fname,
            "reported",
            v_s,
            did,
            p.paragraph_id,
            p.body,
            unit=u_s,
            statistic=st_m.group(0) if st_m else "",
            condition=slice_verbatim(cd_m.group(0), 60) if cd_m else "",
            table_locator=_find_table_ref(paper, v_s),
        )

    if fname == "main_finding_and_limitations":
        find_p = next((p for p in ps if _FINDING_RX.search(p.body)), None)
        lim_p = next((p for p in ps if _LIMIT_RX.search(p.body)), None)
        chosen = find_p or lim_p or ps[-1]
        return _make_cell(
            fname,
            "reported",
            slice_verbatim(chosen.body, 300),
            did,
            chosen.paragraph_id,
            chosen.body,
            unit="",
            condition="includes_limitation_or_omission" if lim_p is not None else "",
        )

    return _make_cell(fname, "not_reported", None, did)


def _extract_target_item(paper: SourcePaper, tf: dict[str, str]) -> dict[str, Any]:
    fid = tf["field_id"]
    desc = tf["description"]
    exp_u = tf.get("expected_unit", "")
    tokens = [
        t for t in re.findall(r"[a-z]{3,}|[\u4e00-\u9fff]{2,}", desc.lower())
        if t not in {"the", "and", "for", "with", "from", "value", "result", "number", "level"}
    ]
    if not tokens:
        return {"field_id": fid, "source_document_id": paper.source_document_id, "status": "extraction_failed", "value": None, "unit": "", "paragraph_id": "", "quote": ""}
    anchor_tok = tokens[0]
    hits: list[tuple[PassageSpan, str, str, bool]] = []
    for p in paper.passages:
        if anchor_tok not in p.body.lower():
            continue
        is_neg = bool(_OMIT_RX.search(p.body))
        m = _METRIC_MEASURE_RX.search(p.body)
        if m:
            hits.append((p, m.group("val"), m.group("unit"), is_neg))
        else:
            bare = re.search(r"(?<![\w.])[-+]?\d+(?:\.\d+)?(?![\w.])", p.body)
            hits.append((p, bare.group(0) if bare else "", exp_u, is_neg))
    if not hits:
        return {"field_id": fid, "source_document_id": paper.source_document_id, "status": "not_reported", "value": None, "unit": "", "paragraph_id": "", "quote": ""}
    if all(h[3] and not h[1] for h in hits):
        p0 = hits[0][0]
        return {"field_id": fid, "source_document_id": paper.source_document_id, "status": "not_reported", "value": None, "unit": "", "paragraph_id": p0.paragraph_id, "quote": slice_verbatim(p0.body, 300)}
    distinct = {f"{h[1]} {h[2]}".strip() for h in hits if h[1] and not h[3]}
    p_best, val_s, unit_s, _ = next((h for h in hits if h[1] and not h[3]), hits[0])
    st = "source_conflict" if len(distinct) > 1 else ("reported" if val_s else "not_reported")
    return {
        "field_id": fid,
        "source_document_id": paper.source_document_id,
        "status": st,
        "value": val_s if st != "not_reported" else None,
        "unit": unit_s if st != "not_reported" else "",
        "paragraph_id": p_best.paragraph_id,
        "quote": slice_verbatim(p_best.body, 300),
        "table_locator": _find_table_ref(paper, val_s) if val_s else None,
    }


def _parse_budget_map(raw: str) -> dict[str, str]:
    pairs: dict[str, str] = {}
    for seg in raw.split(";"):
        if "=" in seg:
            k, v = seg.split("=", 1)
            pairs[k.strip()] = v.strip()
    return pairs


def evaluate_axis_pair(axis: str, va: str, vb: str) -> tuple[str, str]:
    if va == "not_reported" or vb == "not_reported":
        if va == "not_reported" and vb == "not_reported":
            if axis in {"metric", "unit", "pollutant", "budget"}:
                return "conditional", f"{axis}:unreported_in_both"
            return "aligned", ""
        if axis in {"metric", "unit", "pollutant", "budget"}:
            return "divergent", f"{axis}:unreported_asymmetry({va} vs {vb})"
        return "conditional", f"{axis}:unreported_in_one({va} vs {vb})"

    if axis == "unit":
        da, db = unit_dimension(va), unit_dimension(vb)
        if da != db:
            return "divergent", f"unit_incommensurable({va}[{da}] vs {vb}[{db}])"
        if va.lower().replace(" ", "") != vb.lower().replace(" ", ""):
            return "conditional", f"unit_conversion_needed({va} vs {vb})"
        return "aligned", ""

    if axis == "material":
        fa, fb = material_root_family(va), material_root_family(vb)
        if fa != fb:
            return "divergent", f"material_mismatch({va} vs {vb})"
        if va.lower() != vb.lower():
            phases = ("anatase", "mesoporous", "rutile", "brookite", "p25")
            pa = {ph for ph in phases if re.search(rf"\b{ph}\b", va.lower())}
            pb = {ph for ph in phases if re.search(rf"\b{ph}\b", vb.lower())}
            if pa != pb and (pa or pb):
                return "divergent", f"material_phase_mismatch({va} vs {vb})"
        return "aligned", ""

    if axis == "budget":
        ma, mb = _parse_budget_map(va), _parse_budget_map(vb)
        overlap = sorted(set(ma) & set(mb))
        if not overlap:
            return "conditional", f"budget_non_overlapping({va} vs {vb})"
        deltas = [f"{k}:{ma[k]} vs {mb[k]}" for k in overlap if ma[k].lower() != mb[k].lower()]
        if deltas:
            return "divergent", "budget_mismatch(" + "; ".join(deltas) + ")"
        return "aligned", ""

    if va.lower() != vb.lower():
        return "divergent", f"{axis}_mismatch({va} vs {vb})"
    return "aligned", ""


def compare_pair_profiles(pa: dict[str, Any], pb: dict[str, Any]) -> dict[str, Any]:
    axis_status: dict[str, str] = {}
    hard_axes: list[str] = []
    cond_axes: list[str] = []
    hard_reasons: list[str] = []
    cond_notes: list[str] = []

    for ax in AXIS_KEYS:
        st, reason = evaluate_axis_pair(ax, pa["axes"].get(ax, "not_reported"), pb["axes"].get(ax, "not_reported"))
        axis_status[ax] = st
        if st == "divergent":
            hard_axes.append(ax)
            hard_reasons.append(reason)
        elif st == "conditional":
            cond_axes.append(ax)
            cond_notes.append(reason)

    if hard_axes:
        verdict = VERDICT_NONCOMP
    elif cond_axes:
        verdict = VERDICT_CONDITIONAL
    else:
        verdict = VERDICT_DIRECT

    ev_list: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for prof in (pa, pb):
        for fn in ("metric_and_units", "experimental_conditions_and_budget"):
            cell = prof["fields"].get(fn) or {}
            pid = cell.get("paragraph_id", "")
            qt = cell.get("verbatim_quote", "")
            if pid and qt:
                sig = (prof["source_document_id"], pid.lower())
                if sig not in seen:
                    seen.add(sig)
                    ev_list.append({
                        "source_document_id": prof["source_document_id"],
                        "paragraph_id": pid,
                        "quote": slice_verbatim(qt, 300),
                    })

    return {
        "doc_a": pa["source_document_id"],
        "doc_b": pb["source_document_id"],
        "verdict": verdict,
        "comparable": verdict == VERDICT_DIRECT,
        "pooling_permitted": verdict == VERDICT_DIRECT,
        "axis_assessment": axis_status,
        "mismatching_axes": hard_axes,
        "conditional_axes": cond_axes,
        "hard_mismatch_reasons": hard_reasons,
        "confirmation_notes": cond_notes,
        "blocking_reasons": hard_reasons if hard_reasons else cond_notes,
        "normalization_applied_or_refused": (
            "All six axes aligned directly without unit or protocol conversion."
            if verdict == VERDICT_DIRECT
            else (
                f"Requires explicit normalization check on {', '.join(cond_axes)} before pooling."
                if verdict == VERDICT_CONDITIONAL
                else f"Pooling refused due to hard divergence on {', '.join(hard_axes)}."
            )
        ),
        "evidence": ev_list,
    }


def _conflict_class(pair: dict[str, Any]) -> tuple[str, str]:
    if pair["verdict"] == VERDICT_DIRECT:
        return "partial_agreement", "aligned_within_comparable_axes"
    hset = set(pair["mismatching_axes"])
    if hset & {"metric", "unit"}:
        return "unattributable_conflict", "metric_unit_incommensurability"
    if hset & {"pollutant", "material"}:
        return "unattributable_conflict", "sample_material_heterogeneity"
    if hset & {"task", "budget"}:
        return "conflict", "methodological_condition_gap"
    if pair["conditional_axes"]:
        return "unattributable_conflict", "unreported_parameter_confounding"
    return "conflict", "unresolved_empirical_contradiction"


def verify_quote_in_paper(paper: SourcePaper, paragraph_id: str, quote: str) -> tuple[bool, str]:
    qn = norm_match_text(quote)
    if len(qn) < 4:
        return False, "quote_too_short"
    if "..." in quote or "\u2026" in quote:
        return False, "quote_contains_ellipsis"
    pid_low = (paragraph_id or "").strip().lower()
    local_map = {p.paragraph_id.lower(): p.body for p in paper.passages}
    global_map = {p.global_id.lower(): p.body for p in paper.passages}
    if pid_low in local_map and qn in norm_match_text(local_map[pid_low]):
        return True, "exact_paragraph_match"
    if pid_low in global_map and qn in norm_match_text(global_map[pid_low]):
        return True, "exact_global_id_match"
    if qn in norm_match_text(paper.raw_text):
        return True, "same_document_match"
    return False, "quote_not_found_in_cited_document"


def run_deterministic_precheck(snapshot: HarvestSnapshot) -> dict[str, Any]:
    readable = [p for p in snapshot.papers if p.is_readable]
    paper_map = {p.source_document_id: p for p in readable}
    profiles: list[dict[str, Any]] = []
    all_omitted_subs: list[dict[str, str]] = []

    for paper in readable:
        axes = {ax: _detect_axis(ax, paper.raw_text) for ax in AXIS_KEYS}
        omitted_subs = find_omitted_subparams(paper)
        all_omitted_subs.extend(omitted_subs)
        fields = {fn: _extract_field_cell(paper, fn, axes, omitted_subs) for fn in COMMON_FIELD_ORDER}
        tf_items = [_extract_target_item(paper, tf) for tf in snapshot.target_fields]
        profiles.append({
            "source_document_id": paper.source_document_id,
            "filename": paper.filename,
            "axes": axes,
            "fields": fields,
            "target_field_results": tf_items,
            "duplicate_of": paper.duplicate_of,
        })

    prof_map = {p["source_document_id"]: p for p in profiles}
    pairwise = [compare_pair_profiles(pa, pb) for pa, pb in itertools.combinations(profiles, 2)]

    # Maximal directly-comparable cliques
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
                h_list.extend(pr["hard_mismatch_reasons"])
                c_list.extend(pr["confirmation_notes"])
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
    pooling_ledger = [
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

    conflicts: list[dict[str, Any]] = []
    for idx, pr in enumerate(pairwise, start=1):
        cons_st, cat = _conflict_class(pr)
        pa, pb = prof_map[pr["doc_a"]], prof_map[pr["doc_b"]]
        ma, mb = pa["fields"]["metric_and_units"], pb["fields"]["metric_and_units"]
        if pr["verdict"] == VERDICT_DIRECT:
            va_s = f"{ma['value']} {ma['unit']}".strip() if ma["value"] is not None else "not_reported"
            vb_s = f"{mb['value']} {mb['unit']}".strip() if mb["value"] is not None else "not_reported"
            expl = f"{pr['doc_a']} ({va_s}) and {pr['doc_b']} ({vb_s}) satisfy all six comparability axes for controlled comparison."
            deltas = ["controlled_comparison_within_aligned_axes"]
        else:
            deltas = list(pr["blocking_reasons"])[:6]
            drivers = ", ".join(pr["mismatching_axes"] or pr["conditional_axes"])
            expl = f"Quantitative pooling between {pr['doc_a']} and {pr['doc_b']} is blocked ({cat}) because axes diverge on: {drivers}."
        ev_items: list[dict[str, str]] = []
        seen_e: set[tuple[str, str]] = set()
        for prof in (pa, pb):
            added = False
            for fn in ("metric_and_units", "experimental_conditions_and_budget"):
                c = prof["fields"].get(fn) or {}
                if c.get("paragraph_id") and c.get("verbatim_quote"):
                    sig = (prof["source_document_id"], c["paragraph_id"].lower())
                    if sig not in seen_e:
                        seen_e.add(sig)
                        ev_items.append({
                            "source_document_id": prof["source_document_id"],
                            "paragraph_id": c["paragraph_id"],
                            "verbatim_quote": slice_verbatim(c["verbatim_quote"], 300),
                        })
                        added = True
            if not added:
                dp = paper_map.get(prof["source_document_id"])
                if dp and dp.passages:
                    p0 = dp.passages[0]
                    ev_items.append({
                        "source_document_id": dp.source_document_id,
                        "paragraph_id": p0.paragraph_id,
                        "verbatim_quote": slice_verbatim(p0.body, 300),
                    })
        conflicts.append({
            "conflict_id": f"CF{idx:02d}",
            "documents_compared": [pr["doc_a"], pr["doc_b"]],
            "consistency_status": cons_st,
            "driving_axes": list(pr["mismatching_axes"] or pr["conditional_axes"]),
            "attribution_category": cat,
            "condition_deltas": deltas,
            "explanation": expl,
            "evidence": ev_items,
        })

    cards: list[dict[str, Any]] = []
    for idx, prof in enumerate(profiles, start=1):
        mc = prof["fields"]["metric_and_units"]
        fc = prof["fields"]["main_finding_and_limitations"]
        anchor = mc if mc["paragraph_id"] else fc
        unrep = [fn for fn, c in prof["fields"].items() if c["reporting_state"] == "not_reported"]
        cards.append({
            "card_id": f"EC{idx:02d}",
            "source_document_id": prof["source_document_id"],
            "filename": prof["filename"],
            "comparability_subset": subset_of.get(prof["source_document_id"], "NONCOMPARABLE"),
            "claim": (
                f"{prof['axes']['material']} on {prof['axes']['pollutant']}: {mc['value']} {mc['unit']}".strip()
                if mc["value"] is not None
                else slice_verbatim(str(fc["value"] or prof["filename"]), 140)
            ),
            "paragraph_id": anchor["paragraph_id"],
            "verbatim_quote": slice_verbatim(anchor["verbatim_quote"], 320),
            "axes": dict(prof["axes"]),
            "unreported_fields": unrep,
        })

    claims: list[dict[str, Any]] = []
    for idx, prof in enumerate(profiles, start=1):
        mc = prof["fields"]["metric_and_units"]
        fc = prof["fields"]["main_finding_and_limitations"]
        anchor = mc if (mc["paragraph_id"] and mc["verbatim_quote"]) else fc
        if not anchor["verbatim_quote"]:
            continue
        val_txt = f"{mc['value']} {mc['unit']}".strip() if mc["value"] is not None else "no primary metric reported"
        claims.append({
            "claim_id": f"C{idx:03d}",
            "text": f"{prof['source_document_id']} ({prof['axes']['material']}, {prof['axes']['pollutant']}): {val_txt}.",
            "kind": "reported",
            "source_id": prof["filename"],
            "source_document_id": prof["source_document_id"],
            "location": anchor["paragraph_id"],
            "conditions": [f"{k}={v}" for k, v in prof["axes"].items() if v != "not_reported"],
            "evidence": [{
                "paragraph_id": anchor["paragraph_id"],
                "source_id": prof["filename"],
                "source_document_id": prof["source_document_id"],
                "location": f"{prof['source_document_id']}:{anchor['paragraph_id']}",
                "quote": slice_verbatim(anchor["verbatim_quote"], 300),
            }],
        })

    if len(profiles) >= 2 and conflicts:
        ev_pair = [
            {
                "paragraph_id": e["paragraph_id"],
                "source_id": e["source_document_id"],
                "source_document_id": e["source_document_id"],
                "location": f"{e['source_document_id']}:{e['paragraph_id']}",
                "quote": e["verbatim_quote"],
            }
            for e in (conflicts[0].get("evidence") or [])
            if e.get("verbatim_quote")
        ]
        if ev_pair:
            claims.append({
                "claim_id": f"C{len(claims) + 1:03d}",
                "text": (
                    f"Six-axis comparability audit across {len(profiles)} studies identified "
                    f"{len(subsets)} comparable subgroup(s) and retained {len(noncomp)} noncomparable paper(s) without pooling."
                ),
                "kind": "inferred",
                "source_id": ev_pair[0]["source_document_id"],
                "source_document_id": ev_pair[0]["source_document_id"],
                "location": ev_pair[0]["paragraph_id"],
                "conditions": [f"subsets={len(subsets)}", f"noncomparable={len(noncomp)}"],
                "evidence": ev_pair,
            })

    q_txt = slice_verbatim(snapshot.workorder.get("question") or snapshot.instruction or "Multi-document comparison and comparability audit", 200)
    if not profiles:
        answers = [{"question_id": "Q001", "question": q_txt, "answer": "", "status": "insufficient_evidence", "evidence": []}]
    else:
        sub_s = ", ".join(f"{s['subset_id']}({','.join(s['document_ids'])})" for s in subsets) or "none"
        nc_s = ", ".join(n["source_document_id"] for n in noncomp) or "none"
        answers = [{
            "question_id": "Q001",
            "question": q_txt,
            "answer": f"Aligned {len(profiles)} paper(s) across 7 common fields and 6 axes: comparable_subsets=[{sub_s}]; noncomparable_retained=[{nc_s}].",
            "status": "answered" if (len(profiles) >= 2 or not snapshot.multi_doc_required) else "insufficient_evidence",
            "evidence": [c["evidence"][0] for c in claims[:4] if c.get("evidence")],
        }]

    preserved: list[dict[str, Any]] = []
    seen_f: set[str] = set()
    for paper in readable:
        for p in paper.passages:
            for rx, kind in ((_METRIC_MEASURE_RX, "unit_measurement"), (_FIG_REF_RX, "figure_or_table_ref")):
                for hit in rx.finditer(p.body):
                    tok = squeeze_spaces(hit.group(0))
                    sig = f"{paper.source_document_id}:{tok}"
                    if sig in seen_f:
                        continue
                    seen_f.add(sig)
                    preserved.append({
                        "fact_id": f"F{len(preserved) + 1:03d}",
                        "kind": kind,
                        "value": tok,
                        "source_document_id": paper.source_document_id,
                        "paragraph_id": p.paragraph_id,
                        "quote": slice_verbatim(p.body, 280),
                    })
                    if len(preserved) >= 24:
                        break
                if len(preserved) >= 24:
                    break
            if len(preserved) >= 24:
                break

    unreported = [
        {
            "source_document_id": p["source_document_id"],
            "field": fn,
            "reporting_state": "not_reported",
            "value": None,
            "paragraph_id": c["paragraph_id"],
            "quote": slice_verbatim(c["verbatim_quote"], 300) if c["verbatim_quote"] else "",
        }
        for p in profiles
        for fn, c in p["fields"].items()
        if c["reporting_state"] == "not_reported"
    ]

    omitted_by_doc: dict[str, list[str]] = {}
    for item in all_omitted_subs:
        omitted_by_doc.setdefault(item["source_document_id"], []).append(item["parameter"])

    ambiguous = [
        {
            "source_document_id": p["source_document_id"],
            "field": fn,
            "reporting_state": "ambiguous",
            "reason": c["condition"] or "partial_conditions_with_omitted_subparameters",
            "omitted_subparameters": omitted_by_doc.get(p["source_document_id"], []),
            "paragraph_id": c["paragraph_id"],
            "quote": slice_verbatim(c["verbatim_quote"], 300) if c["verbatim_quote"] else "",
        }
        for p in profiles
        for fn, c in p["fields"].items()
        if c["reporting_state"] == "ambiguous"
    ]

    multi_ok = len(profiles) >= 2 or not snapshot.multi_doc_required
    null_ok = all(
        c["value"] is None
        for p in profiles
        for c in p["fields"].values()
        if c["reporting_state"] == "not_reported"
    )
    audit_rules = [
        {"id": "A01", "rule": "multi_document_coverage_requirement", "status": "pass" if multi_ok else "fail"},
        {"id": "A02", "rule": "seven_field_groups_populated_per_doc", "status": "pass" if bool(profiles) else "fail"},
        {"id": "A03", "rule": "unreported_cells_null_zero_fabrication", "status": "pass" if null_ok else "fail"},
        {"id": "A04", "rule": "six_axis_comparability_pretest_executed", "status": "pass" if (len(profiles) < 2 or bool(pairwise)) else "fail"},
        {"id": "A05", "rule": "all_readable_and_noncomparable_docs_retained", "status": "pass" if len(profiles) == len(readable) else "fail"},
        {"id": "A06", "rule": "conflict_attribution_and_evidence_cards_grounded", "status": "pass" if (len(profiles) < 2 or (bool(cards) and bool(conflicts))) else "fail"},
    ]

    return {
        "profiles": profiles,
        "pairwise_audits": pairwise,
        "comparable_subsets": subsets,
        "noncomparable_conditions": noncomp,
        "subset_of_doc": subset_of,
        "pooling_ledger": pooling_ledger,
        "conflict_attribution": conflicts,
        "evidence_cards": cards,
        "claims": claims,
        "answers": answers,
        "preserved_facts": preserved,
        "unreported_cells": unreported,
        "ambiguous_cells": ambiguous,
        "omitted_subparameters": all_omitted_subs,
        "audit_rules": audit_rules,
    }
