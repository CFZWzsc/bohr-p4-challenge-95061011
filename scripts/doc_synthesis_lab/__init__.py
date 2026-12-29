"""Clean-room multi-document comparison and comparability synthesis toolkit."""

from __future__ import annotations

from .schema_models import (
    CANONICAL_AXES,
    COMMON_FIELD_SPECS,
    AxisJudgment,
    AxisVerdict,
    ConflictCategory,
    ConflictItem,
    ContractFieldSpec,
    EvidenceCardItem,
    EvidenceSpan,
    FieldEntry,
    ManifestDoc,
    PairAudit,
    PaperRecord,
    ParagraphRecord,
    ReportingState,
    RunStatus,
    SynthesisBundle,
    UncertaintyNote,
)

__version__ = "2.1.0"

__all__ = [
    "__version__",
    "CANONICAL_AXES",
    "COMMON_FIELD_SPECS",
    "AxisJudgment",
    "AxisVerdict",
    "ConflictCategory",
    "ConflictItem",
    "ContractFieldSpec",
    "EvidenceCardItem",
    "EvidenceSpan",
    "FieldEntry",
    "ManifestDoc",
    "PairAudit",
    "PaperRecord",
    "ParagraphRecord",
    "ReportingState",
    "RunStatus",
    "SynthesisBundle",
    "UncertaintyNote",
]
