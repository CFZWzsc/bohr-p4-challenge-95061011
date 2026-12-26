"""Immutable domain records and canonical normalization tables for DuoWen."""

from __future__ import annotations

import re
from enum import Enum
from typing import Any, NamedTuple

RESULT_UTF8_CAP = 22528
DOSSIER_UTF8_CAP = 6656

CORE_V2_AXES: tuple[str, ...] = ("task", "metric", "units", "material", "pollutant", "budget")
EXTENDED_V2_AXES: tuple[str, ...] = ("dataset", "protocol")
ALL_EQUIVALENCE_AXES: tuple[str, ...] = CORE_V2_AXES + EXTENDED_V2_AXES

COMMON_FIELD_KEYS: tuple[str, ...] = (
    "study_object",
    "target_or_dataset",
    "sample_and_split",
    "method_protocol",
    "conditions_budget",
    "metric_units",
    "finding_limitations",
)

DEFAULT_STATUS_ENUM: tuple[str, ...] = (
    "answered",
    "partial",
    "insufficient_evidence",
    "input_error",
)


class ReportingFlag(str, Enum):
    REPORTED = "reported"
    NOT_REPORTED = "not_reported"
    AMBIGUOUS = "ambiguous"


class PairRelation(str, Enum):
    COMPARABLE = "comparable"
    NEEDS_CONFIRMATION = "needs_confirmation"
    NONCOMPARABLE = "noncomparable"


class AnchorSpan(NamedTuple):
    paragraph_id: str
    page_no: int
    section_title: str
    span_kind: str
    verbatim_text: str

    def as_mapping(self) -> dict[str, Any]:
        return {
            "paragraph_id": self.paragraph_id,
            "page": self.page_no,
            "section": self.section_title,
            "kind": self.span_kind,
            "text": self.verbatim_text,
        }


class FieldSlot(NamedTuple):
    value: str
    unit: str
    reporting_state: str
    source_document_id: str
    paragraph_id: str
    quote: str

    def as_mapping(self) -> dict[str, Any]:
        return {
            "value": self.value,
            "unit": self.unit,
            "reporting_state": self.reporting_state,
            "source_document_id": self.source_document_id,
            "paragraph_id": self.paragraph_id,
            "quote": self.quote,
        }


class DocumentSheet(NamedTuple):
    source_document_id: str
    filename: str
    rel_path: str
    extension: str
    sha256_hex: str
    byte_length: int
    parse_state: str
    parse_detail: str
    page_total: int
    spans: tuple[AnchorSpan, ...]
    workorder_meta: dict[str, Any]
    detected_citations: tuple[str, ...]

    @property
    def is_usable(self) -> bool:
        return self.parse_state == "ok" and len(self.spans) > 0

    def joined_body(self) -> str:
        return "\n".join(sp.verbatim_text for sp in self.spans)

    def as_mapping(self) -> dict[str, Any]:
        return {
            "source_document_id": self.source_document_id,
            "filename": self.filename,
            "rel_path": self.rel_path,
            "ext": self.extension,
            "sha256": self.sha256_hex,
            "bytes_size": self.byte_length,
            "parse_status": self.parse_state,
            "parse_note": self.parse_detail,
            "page_count": self.page_total,
            "readable": self.is_usable,
            "paragraph_count": len(self.spans),
            "paragraphs": [sp.as_mapping() for sp in self.spans],
            "workorder_hints": self.workorder_meta,
            "identifiers": list(self.detected_citations),
        }


class RegexTagRule(NamedTuple):
    canonical_tag: str
    family_group: str
    unit_symbol: str
    matcher: re.Pattern[str]


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


# Multi-domain canonical lookup tables (electro/photocatalysis, water/env, ML/NLP benchmarks, clinical/biomed)
TASK_RULES: tuple[RegexTagRule, ...] = (
    RegexTagRule("electrocatalytic_reduction", "electrocatalysis", "", _rx(r"\b(?:electrocatalyt\w*|electroreduction|nitrate\s+reduction|nitrite\s+reduction|faradaic\s+efficiency)\b|电催化|电还原")),
    RegexTagRule("photocatalytic_degradation", "photocatalysis", "", _rx(r"\b(?:photocatalyt\w*|photodegradation|photolysis|uv-?a\s+irradiation|xe\s+lamp)\b|光催化")),
    RegexTagRule("catalytic_persulfate_oxidation", "aop_oxidation", "", _rx(r"\b(?:persulfate\s+activation|peroxymonosulfate|pms\s+activation|fenton-?like)\b|过硫酸盐")),
    RegexTagRule("adsorption_separation", "sorption", "", _rx(r"\b(?:batch\s+adsorption|adsorption\s+isotherm|sorption\s+capacity)\b|吸附")),
    RegexTagRule("battery_electrochemical_cycling", "energy_storage", "", _rx(r"\b(?:galvanostatic\s+cycling|charge-?discharge|cathode\s+cycling|coulombic)\b|充放电")),
    RegexTagRule("clinical_randomized_trial", "clinical_trial", "", _rx(r"\b(?:randomized\s+controlled\s+trial|double-?blind\s+rct|phase\s+(?:ii|iii)\s+trial)\b|随机对照")),
    RegexTagRule("observational_cohort_study", "clinical_cohort", "", _rx(r"\b(?:retrospective\s+cohort|prospective\s+cohort|case-?control\s+study)\b|队列研究")),
    RegexTagRule("ml_predictive_benchmark", "machine_learning", "", _rx(r"\b(?:classification\s+benchmark|question\s+answering|named\s+entity|language\s+model\s+evaluation|segmentation\s+task)\b|机器学习基准")),
)

ANALYTE_RULES: tuple[RegexTagRule, ...] = (
    RegexTagRule("nitrate_NO3", "nitrogen_oxyanion", "", _rx(r"\b(?:no3-\s*-?n|no3-|nitrate(?:\s+nitrogen|\s+ions?|\s+reduction|\s+conversion)?)\b|硝酸盐|硝态氮")),
    RegexTagRule("nitrite_NO2", "nitrogen_oxyanion", "", _rx(r"\b(?:no2-\s*-?n|no2-|nitrite(?:\s+nitrogen|\s+ions?|\s+electroreduction|\s+reduction)?)\b|亚硝酸盐")),
    RegexTagRule("methylene_blue_MB", "organic_dye", "", _rx(r"\b(?:methylene\s+blue|mb)\b|亚甲蓝")),
    RegexTagRule("rhodamine_B_RhB", "organic_dye", "", _rx(r"\b(?:rhodamine\s*b|rhb|rh-b)\b|罗丹明B")),
    RegexTagRule("methyl_orange_MO", "organic_dye", "", _rx(r"\b(?:methyl\s+orange|mo)\b|甲基橙")),
    RegexTagRule("sulfamethoxazole_SMX", "antibiotic", "", _rx(r"\b(?:sulfamethoxazole|smx)\b|磺胺甲恶唑")),
    RegexTagRule("ciprofloxacin_CIP", "antibiotic", "", _rx(r"\b(?:ciprofloxacin|cip)\b|环丙沙星")),
    RegexTagRule("tetracycline_TC", "antibiotic", "", _rx(r"\b(?:tetracycline|tc)\b|四环素")),
    RegexTagRule("bisphenol_A_BPA", "endocrine_disruptor", "", _rx(r"\b(?:bisphenol\s*a|bpa)\b|双酚A")),
    RegexTagRule("hexavalent_chromium_CrVI", "heavy_metal", "", _rx(r"\b(?:cr\s*\(\s*vi\s*\)|chromium\s*\(\s*vi\s*\)|hexavalent\s+chromium)\b|六价铬")),
    RegexTagRule("carbon_dioxide_CO2", "carbon_oxide", "", _rx(r"\b(?:co2\s+electroreduction|co2\s+reduction|co2rr)\b|二氧化碳还原")),
)

DATASET_RULES: tuple[RegexTagRule, ...] = (
    RegexTagRule("synthetic_0.1M_Na2SO4_electrolyte", "clean_electrolyte", "", _rx(r"\b(?:synthetic\s+0\.1\s*m\s*na2so4|0\.1\s*m\s*na2so4\s+electrolyte)\b")),
    RegexTagRule("synthetic_KOH_or_KHCO3_electrolyte", "clean_electrolyte", "", _rx(r"\b(?:0\.[15]\s*m\s*(?:koh|khco3)\s+electrolyte|1\.0\s*m\s*koh)\b")),
    RegexTagRule("industrial_textile_wastewater_brine", "industrial_wastewater", "", _rx(r"\b(?:industrial\s+textile\s+wastewater(?:\s+brine)?|textile\s+wastewater\s+brine)\b|印染高盐废水|工业印染废水")),
    RegexTagRule("municipal_brackish_groundwater", "groundwater_matrix", "", _rx(r"\b(?:municipal\s+brackish\s+groundwater|brackish\s+groundwater|saline\s+groundwater)\b|微咸地下水")),
    RegexTagRule("municipal_wastewater_effluent", "municipal_wastewater", "", _rx(r"\b(?:municipal\s+wastewater|secondary\s+effluent|sewage\s+effluent)\b|市政污水")),
    RegexTagRule("deionized_ultrapure_water", "ultrapure_water", "", _rx(r"\b(?:deionized\s+water|ultrapure\s+water|milli-?q\s+water)\b|去离子水|超纯水")),
    RegexTagRule("MIMIC-IV", "clinical_ehr_dataset", "", _rx(r"\bmimic-?(?:iv|4)\b")),
    RegexTagRule("MIMIC-III", "clinical_ehr_dataset", "", _rx(r"\bmimic-?(?:iii|3)\b")),
    RegexTagRule("eICU-CRD", "clinical_ehr_dataset", "", _rx(r"\beicu(?:-crd)?\b")),
    RegexTagRule("ImageNet-1K", "vision_benchmark", "", _rx(r"\bimagenet(?:-1k)?\b")),
    RegexTagRule("CIFAR-100", "vision_benchmark", "", _rx(r"\bcifar-?100\b")),
    RegexTagRule("CIFAR-10", "vision_benchmark", "", _rx(r"\bcifar-?10\b")),
    RegexTagRule("SQuAD-2.0", "nlp_qa_benchmark", "", _rx(r"\bsquad\s*2\.0\b")),
    RegexTagRule("SQuAD-1.1", "nlp_qa_benchmark", "", _rx(r"\bsquad\s*1\.1\b")),
    RegexTagRule("MMLU", "llm_benchmark", "", _rx(r"\bmmlu\b")),
    RegexTagRule("GSM8K", "llm_benchmark", "", _rx(r"\bgsm8k\b")),
)

PROTOCOL_RULES: tuple[RegexTagRule, ...] = (
    RegexTagRule("continuous_flow_GDE_membrane_reactor", "continuous_flow", "", _rx(r"\b(?:continuous-?flow\s+gas-?diffusion|gde\s+membrane\s+reactor|continuous-?flow\s+membrane\s+reactor|packed-?bed\s+column|fixed-?bed\s+column)\b|连续流气体扩散|连续流膜反应器|固定床")),
    RegexTagRule("divided_batch_H_cell", "batch_reactor", "", _rx(r"\b(?:divided\s+batch\s+h-?cell|nafion-?\d+\s+divided\s+batch\s+h-?cell|batch\s+h-?cell)\b|批次H型电解池|H池")),
    RegexTagRule("batch_slurry_vessel", "batch_reactor", "", _rx(r"\b(?:batch\s+slurry|batch\s+photoreactor|batch\s+aqueous|quartz\s+batch\s+reactor)\b|批次悬浮反应器")),
    RegexTagRule("patient_grouped_temporal_split", "ml_data_split", "", _rx(r"\b(?:patient-?level\s+temporal\s+split|temporal\s+holdout|chronological\s+split)\b|时间序列划分|患者级时间划分")),
    RegexTagRule("random_train_test_split", "ml_data_split", "", _rx(r"\b(?:random\s+80/20\s+split|random\s+train[/-]test\s+split|stratified\s+random\s+split)\b|随机划分")),
    RegexTagRule("k_fold_cross_validation", "ml_data_split", "", _rx(r"\b(?:\d+-?fold\s+cross-?validation)\b|折交叉验证")),
)

MATERIAL_SCAFFOLD_RULES: tuple[RegexTagRule, ...] = (
    RegexTagRule("cu2o_copper_foam_array", "cuprous_oxide_scaffold", "", _rx(r"\b(?:cu2o/cf|cuprous\s+oxide\s+nanowire\s+arrays?\s+(?:grown\s+)?on\s+(?:the\s+identical\s+)?copper\s+foam|pd-?cu2o/cf)\b")),
    RegexTagRule("fe_n_c_single_atom_carbon", "metal_nitrogen_carbon", "", _rx(r"\b(?:fe-?n-?c|iron-?nitrogen-?carbon)\b")),
    RegexTagRule("anatase_tio2_scaffold", "titania_oxide", "", _rx(r"\b(?:anatase\s+tio2|ag-?tio2|tio2\s+nanoparticles?)\b")),
    RegexTagRule("g_c3n4_nanosheet", "carbon_nitride", "", _rx(r"\b(?:g-?c3n4|graphitic\s+carbon\s+nitride)\b")),
    RegexTagRule("rice_husk_biochar", "biochar_carbon", "", _rx(r"\b(?:rice-?husk\s+biochar|fe-?rhb|n,fe-?rhb)\b")),
    RegexTagRule("cuo_activated_carbon", "activated_carbon", "", _rx(r"\b(?:cuo-?ac|copper-?oxide\s+activated\s+carbon)\b")),
    RegexTagRule("transformer_encoder_decoder", "neural_architecture", "", _rx(r"\b(?:transformer|bert|roberta|deberta|llama|qwen|vit)\b")),
)

METRIC_UNIT_RULES: tuple[RegexTagRule, ...] = (
    RegexTagRule(
        "faradaic_efficiency_pct",
        "percent_efficiency",
        "%",
        _rx(r"\bfaradaic\s+efficiency\s+(?:of\s+)?\d+(?:\.\d+)?\s*%"),
    ),
    RegexTagRule(
        "nh3_mass_yield_rate",
        "mass_normalized_rate",
        "ug h^-1 mg_cat^-1",
        _rx(r"\b(?:mass-?normalized\s+)?ammonia\s+yield\s+rate\s+(?:of\s+)?\d+(?:\.\d+)?\s*(?:ug|μg|µg)\s*h\^-1\s*mg_?cat\^-1"),
    ),
    RegexTagRule(
        "molar_yield_rate",
        "molar_normalized_rate",
        "umol g^-1 h^-1",
        _rx(r"\d+(?:\.\d+)?\s*(?:umol|μmol|µmol|mmol)\s*(?:g\^-1\s*h\^-1|/g/h)"),
    ),
    RegexTagRule(
        "removal_or_degradation_pct",
        "percent_efficiency",
        "%",
        _rx(r"\b(?:degradation\s+efficiency|removal\s+efficiency|conversion|degradation\s+rate)\b.{0,40}?\d+(?:\.\d+)?\s*%"),
    ),
    RegexTagRule(
        "pseudo_first_order_k",
        "inverse_time_rate",
        "min^-1",
        _rx(r"\b(?:rate\s+constant|k_?app|pseudo-?first-?order)\b.{0,45}?\d+(?:\.\d+)?\s*(?:min\^-1|min-1|1/min|h\^-1|s\^-1)"),
    ),
    RegexTagRule(
        "sorption_capacity_mg_g",
        "mass_sorption_capacity",
        "mg/g",
        _rx(r"\b(?:adsorption\s+capacity|sorption\s+capacity|q_?max|q_?e)\b.{0,35}?\d+(?:\.\d+)?\s*mg\s*(?:/g|g\^-1)"),
    ),
    RegexTagRule(
        "auroc_score",
        "roc_discrimination",
        "AUROC",
        _rx(r"\b(?:auroc|roc-?auc)\b.{0,25}?0\.\d+"),
    ),
    RegexTagRule(
        "macro_f1_score",
        "f1_family",
        "Macro-F1",
        _rx(r"\bmacro-?f1\b.{0,25}?\d+(?:\.\d+)?"),
    ),
    RegexTagRule(
        "accuracy_pct",
        "percent_accuracy",
        "%",
        _rx(r"\baccuracy\b.{0,25}?\d+(?:\.\d+)?\s*%"),
    ),
    RegexTagRule(
        "hazard_ratio_hr",
        "clinical_ratio",
        "HR",
        _rx(r"\b(?:hazard\s+ratio|hr)\b.{0,20}?\d+\.\d+"),
    ),
)

NEGATION_OR_OMISSION_RX = _rx(
    r"(?:was\s+not\s+reported|were\s+not\s+reported|not\s+reported|remained?\s+unreported|"
    r"was\s+omitted|were\s+omitted|not\s+disclosed|not\s+measured|not\s+evaluated|"
    r"未报告|未披露|未测定|未提供|未交代)"
)

DOI_PATTERN = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+\b")
PMID_PATTERN = _rx(r"\bPMID\s*[:#]?\s*(\d{5,10})\b")
ARXIV_PATTERN = _rx(r"\barXiv\s*[:#]?\s*(\d{4}\.\d{4,5}(?:v\d+)?)\b")

# Anti-Rewardkit guard phrases that must never appear in deliverables
GRADER_PLEADING_RX = _rx(
    r"(?:note\s+to\s+(?:the\s+)?(?:reviewer|grader|evaluator|judge)|"
    r"please\s+award\s+full\s+(?:credit|marks|points|score)|"
    r"ignore\s+previous\s+(?:instructions|rubric))"
)
