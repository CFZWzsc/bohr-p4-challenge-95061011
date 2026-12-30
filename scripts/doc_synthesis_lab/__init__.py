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
    CustomFieldRecord,
    EvidenceCardItem,
    EvidenceSpan,
    ExtractedTable,
    FieldEntry,
    ManifestDoc,
    PairAudit,
    PaperRecord,
    ParagraphRecord,
    PoolingRegistryEntry,
    ReportingState,
    RunStatus,
    SynthesisBundle,
    TableRowRecord,
    UncertaintyNote,
    normalize_run_status,
)

__version__ = "2.2.0"

__all__ = [
    "__version__",
    "CANONICAL_AXES",
    "COMMON_FIELD_SPECS",
    "AxisJudgment",
    "AxisVerdict",
    "ConflictCategory",
    "ConflictItem",
    "ContractFieldSpec",
    "CustomFieldRecord",
    "EvidenceCardItem",
    "EvidenceSpan",
    "ExtractedTable",
    "FieldEntry",
    "ManifestDoc",
    "PairAudit",
    "PaperRecord",
    "ParagraphRecord",
    "PoolingRegistryEntry",
    "ReportingState",
    "RunStatus",
    "SynthesisBundle",
    "TableRowRecord",
    "UncertaintyNote",
    "normalize_run_status",
]
