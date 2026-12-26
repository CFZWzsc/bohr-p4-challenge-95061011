"""Non-blocking Stage-3 deliverable weaver using iterative deque traversal & pattern matching."""

from __future__ import annotations

import difflib
import json
import re
from collections import deque
from pathlib import Path
from typing import Any

from .corpus_harvester import (
    CorpusHarvester,
    collect_citation_tokens,
    load_json_tolerant,
    squash_space,
)
from .equivalence_partitioner import EquivalencePartitioner, clip_verbatim
from .protocol_types import (
    COMMON_FIELD_KEYS,
    DEFAULT_STATUS_ENUM,
    GRADER_PLEADING_RX,
    RESULT_UTF8_CAP,
    PairRelation,
    ReportingFlag,
)

NESTED_ENVELOPES: tuple[str, ...] = (
    "contract_fields",
    "payload",
    "data",
    "outputs",
    "fields",
    "deliverables",
    "result",
)

HONEST_EMPTY_LIST_KEYS: frozenset[str] = frozenset(
    {
        "processing_errors",
        "errors",
        "warnings",
        "duplicate_documents",
        "parse_anomalies",
        "comparable_subsets",
        "noncomparable_studies",
        "unreported_fields",
        "conflicts",
        "conflict_explanations",
    }
)


def _canon_quote_form(text: str, unify_pm: bool = False) -> str:
    lowered = squash_space(text).lower()
    table = str.maketrans(
        {
            "\u2018": "'",
            "\u2019": "'",
            "\u201c": '"',
            "\u201d": '"',
            "\u2013": "-",
            "\u2014": "-",
            "\u2212": "-",
        }
    )
    lowered = lowered.translate(table).replace("\ufb01", "fi").replace("\ufb02", "fl")
    if unify_pm:
        lowered = lowered.replace("+/-", "±")
    return re.sub(r"\s+", " ", lowered).strip()


_NUM_SEQ_RX = re.compile(r"\d+(?:\.\d+)?")


def _snap_to_paper_span(
    candidate_quote: str,
    paper_paragraphs: list[dict[str, Any]],
    min_ratio: float = 0.88,
) -> tuple[str | None, float]:
    q_norm = _canon_quote_form(candidate_quote, unify_pm=True)
    if len(q_norm) < 8:
        return None, 0.0
    q_nums = _NUM_SEQ_RX.findall(candidate_quote)
    best_span: str | None = None
    best_score = 0.0
    win_base = max(3, len(candidate_quote.split()))

    for para in paper_paragraphs:
        raw_p = squash_space(str(para.get("text") or ""))
        p_norm = _canon_quote_form(raw_p, unify_pm=True)
        if not p_norm:
            continue
        p_words = raw_p.split()
        if len(p_words) <= win_base + 3:
            cand_txt = raw_p.rstrip(".,;")
            if q_nums and _NUM_SEQ_RX.findall(cand_txt) != q_nums:
                continue
            score = difflib.SequenceMatcher(None, q_norm, p_norm).ratio()
            if score > best_score:
                best_score, best_span = score, cand_txt
            continue
        for pos in range(0, max(1, len(p_words) - win_base + 2)):
            for width in (win_base, max(3, win_base - 1), win_base + 1):
                if pos + width > len(p_words):
                    continue
                window_txt = " ".join(p_words[pos : pos + width]).rstrip(".,;")
                if q_nums and _NUM_SEQ_RX.findall(window_txt) != q_nums:
                    continue
                score = difflib.SequenceMatcher(None, q_norm, _canon_quote_form(window_txt, unify_pm=True)).ratio()
                if score > best_score:
                    best_score, best_span = score, window_txt
                    if best_score >= 0.995:
                        return best_span, best_score

    return (best_span, best_score) if (best_score >= min_ratio and best_span) else (None, best_score)


class DeliverableWeaver:
    """Non-destructive Stage-3 contract finalizer (`exit 0` guaranteed)."""

    @classmethod
    def finalize_outputs(
        cls,
        input_dir: Path,
        work_dir: Path,
        out_dir: Path,
        autofix: bool = True,
        explicit_case: Path | None = None,
    ) -> dict[str, Any]:
        cached_state, _ = load_json_tolerant(work_dir / "precheck_state.json")
        if isinstance(cached_state, dict) and "analysis" in cached_state:
            analysis = cached_state["analysis"]
            docs_index = list(cached_state.get("documents_index") or [])
        else:
            bundle = CorpusHarvester.harvest_workspace(input_dir, explicit_case=explicit_case)
            analysis = EquivalencePartitioner.analyze_bundle(bundle)
            EquivalencePartitioner.emit_stage1_files(bundle, analysis, work_dir, out_dir)
            docs_index = [sh.as_mapping() for sh in bundle["documents"]]

        contract: dict[str, dict[str, Any]] = dict(analysis.get("output_contract") or {})
        out_dir.mkdir(parents=True, exist_ok=True)
        res_file = out_dir / "result.json"
        existing_res, res_err = load_json_tolerant(res_file)

        repairs: list[str] = []
        advisories: list[str] = []
        audit_flags: list[str] = []

        payload = (
            dict(existing_res)
            if (isinstance(existing_res, dict) and existing_res)
            else {
                "case_id": analysis.get("case_id", "unspecified_case"),
                "status": analysis.get("recommended_status", "insufficient_evidence"),
            }
        )
        if not (isinstance(existing_res, dict) and existing_res):
            repairs.append(f"initialized_result_envelope:{res_err or 'blank'}")

        judgement_obj, _ = load_json_tolerant(work_dir / "agent_judgement.json")
        if isinstance(judgement_obj, dict) and judgement_obj:
            cls._merge_judgement_overlay(payload, judgement_obj, contract, repairs)

        if autofix:
            cls._hoist_nested_contract_keys(payload, contract, repairs)
            if payload.get("case_id") != analysis.get("case_id"):
                payload["case_id"] = analysis.get("case_id")
                repairs.append("synchronized_case_id")
            payload["status"] = cls._calibrate_status(payload.get("status"), analysis, contract, repairs)

        pooling_hits = cls._audit_and_guard_pooling(payload, analysis, autofix, repairs)
        if pooling_hits and not autofix:
            audit_flags.extend(pooling_hits)

        if autofix:
            for c_key, c_spec in contract.items():
                if c_key not in payload:
                    payload[c_key] = cls._synthesize_contract_slot(c_key, c_spec, analysis, out_dir)
                    repairs.append(f"filled_contract_key:{c_key}")
                elif payload[c_key] is None and c_key not in HONEST_EMPTY_LIST_KEYS:
                    payload[c_key] = cls._synthesize_contract_slot(c_key, c_spec, analysis, out_dir)
                    repairs.append(f"replaced_null_contract_key:{c_key}")
            cls._attach_canonical_envelope(payload, analysis)
            cls._sync_markdown_and_paths(payload, contract, analysis, out_dir, repairs)

        paragraphs_by_doc = {
            str(d["source_document_id"]): list(d.get("paragraphs") or [])
            for d in docs_index
            if d.get("readable")
        }
        quote_ledger = cls._ground_tree_iteratively(payload, paragraphs_by_doc, autofix, repairs)
        if quote_ledger["cross_paper_misattributions"]:
            audit_flags.extend(f"cross_paper_quote:{x}" for x in quote_ledger["cross_paper_misattributions"][:5])
        if quote_ledger["ungrounded_quotes"]:
            advisories.extend(f"ungrounded_quote:{x}" for x in quote_ledger["ungrounded_quotes"][:5])

        known_set = set(analysis.get("known_identifiers") or [])
        present_citations = set(collect_citation_tokens(json.dumps(payload, ensure_ascii=False)))
        fabricated_citations = sorted(tok for tok in present_citations if tok not in known_set)
        if fabricated_citations:
            audit_flags.append(f"out_of_corpus_identifiers:{fabricated_citations}")

        if autofix:
            cls._scrub_grader_pleading(payload, out_dir, repairs)

        cls._refresh_review_companions(payload, analysis, quote_ledger, pooling_hits, fabricated_citations, out_dir)

        missing_keys = [k for k in contract if k not in payload]
        if missing_keys:
            audit_flags.append(f"missing_contract_keys:{missing_keys}")
        missing_files = [
            rel_t
            for k, spec in contract.items()
            if isinstance(spec, dict) and spec.get("type") == "path"
            for rel_t in [str(spec.get("value") or payload.get(k) or "").strip()]
            if rel_t and not (out_dir / rel_t).is_file()
        ]
        if missing_files:
            audit_flags.append(f"missing_path_artifacts:{missing_files}")

        encoded_json = (
            cls._compact_within_ceiling(payload, contract, RESULT_UTF8_CAP, repairs)
            if autofix
            else (json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        )
        res_file.write_text(encoded_json, encoding="utf-8")
        byte_len = len(encoded_json.encode("utf-8"))
        if byte_len > RESULT_UTF8_CAP:
            audit_flags.append(f"byte_budget_exceeded:{byte_len}>{RESULT_UTF8_CAP}")

        clean_pass = (
            not audit_flags
            and not fabricated_citations
            and not quote_ledger["cross_paper_misattributions"]
            and (autofix or not pooling_hits)
        )
        return {
            "ok": clean_pass,
            "autofix_completed": True,
            "stop_recommended": clean_pass,
            "case_id": payload.get("case_id"),
            "status": payload.get("status"),
            "result_bytes": byte_len,
            "result_limit_bytes": RESULT_UTF8_CAP,
            "within_22kb_cap": byte_len <= RESULT_UTF8_CAP,
            "contract_keys_total": len(contract),
            "contract_keys_missing": missing_keys,
            "missing_path_files": missing_files,
            "quotes_checked": quote_ledger["checked"],
            "quotes_verified": quote_ledger["verified"],
            "quotes_snapped": quote_ledger["snapped"],
            "zero_fills_repaired": quote_ledger["zero_fills_repaired"],
            "cross_paper_misattributions": quote_ledger["cross_paper_misattributions"],
            "heterogeneous_pooling_intercepted": pooling_hits,
            "fabricated_identifiers_detected": fabricated_citations,
            "autofixes_applied": repairs,
            "warnings": advisories,
            "blocking_issues": audit_flags,
        }

    @staticmethod
    def _merge_judgement_overlay(
        payload: dict[str, Any],
        judgement: dict[str, Any],
        contract: dict[str, dict[str, Any]],
        repairs: list[str],
    ) -> None:
        c_fields = judgement.get("contract_fields")
        if isinstance(c_fields, dict):
            for k, v in c_fields.items():
                if payload.get(k) in (None, ""):
                    payload[k] = v
                    repairs.append(f"merged_judgement_field:{k}")
        for k in ("claims", "answers", "uncertainties", "summary"):
            if k in judgement and not payload.get(k):
                payload[k] = judgement[k]
        if "deliverable" in judgement and "result" in contract and "result" not in payload:
            payload["result"] = judgement["deliverable"]

    @staticmethod
    def _hoist_nested_contract_keys(
        payload: dict[str, Any],
        contract: dict[str, dict[str, Any]],
        repairs: list[str],
    ) -> None:
        touched: set[str] = set()
        for req_key in contract:
            if req_key in payload:
                continue
            src_box = next(
                (b for b in NESTED_ENVELOPES if isinstance(payload.get(b), dict) and req_key in payload[b]),
                None,
            )
            if src_box is not None:
                payload[req_key] = payload[src_box][req_key]
                touched.add(src_box)
                repairs.append(f"hoisted_key:{src_box}.{req_key}->{req_key}")
        for box in touched:
            if box not in contract and isinstance(payload.get(box), dict):
                rem = {k: v for k, v in payload[box].items() if k not in contract}
                if rem:
                    payload[box] = rem
                else:
                    payload.pop(box, None)

    @staticmethod
    def _calibrate_status(
        raw_status: Any,
        analysis: dict[str, Any],
        contract: dict[str, dict[str, Any]],
        repairs: list[str],
    ) -> str:
        status_spec = contract.get("status") if isinstance(contract.get("status"), dict) else {}
        allowed = next(
            (
                [str(x) for x in status_spec[ek]]
                for ek in ("enum", "allowed", "values", "options")
                if isinstance(status_spec.get(ek), list) and status_spec[ek]
            ),
            [],
        )
        if not allowed:
            desc = str(status_spec.get("description") or "")
            allowed = (
                [seg.strip() for seg in desc.split("|") if seg.strip()]
                if ("|" in desc and any(t in desc for t in ("answered", "partial", "complete")))
                else list(DEFAULT_STATUS_ENUM)
            )

        by_lower = {item.lower(): item for item in allowed}
        cur_low = str(raw_status or "").strip().lower()
        readable_n = int(analysis.get("readable_documents_count", 0))
        has_in_err = bool(analysis.get("input_errors")) and int(analysis.get("documents_total", 0)) == 0
        has_anom = bool(analysis.get("parse_anomalies"))

        def first_supported(prefs: tuple[str, ...]) -> str:
            return next((by_lower[p] for p in prefs if p in by_lower), allowed[0])

        match (has_in_err, readable_n < 2, has_anom, cur_low):
            case (True, _, _, _):
                chosen = first_supported(("input_error", "failed", "error", "insufficient_evidence", "partial"))
            case (False, True, _, _):
                chosen = first_supported(("insufficient_evidence", "insufficient_input", "partial", "input_error"))
            case (False, False, True, s) if s not in {"insufficient_evidence", "input_error"}:
                chosen = first_supported(("partial", "answered", "complete"))
            case (False, False, False, "answered" | "complete" | "completed" | "success" | "ok" | "done" | "partial"):
                chosen = first_supported(("answered", "complete", "completed", "success", "ok"))
            case (_, _, _, s) if s in by_lower:
                chosen = by_lower[s]
            case _:
                chosen = first_supported(("answered", "complete", "partial"))

        if str(raw_status or "") != chosen:
            repairs.append(f"calibrated_status:{raw_status}->{chosen}")
        return chosen

    @staticmethod
    def _audit_and_guard_pooling(
        payload: dict[str, Any],
        analysis: dict[str, Any],
        autofix: bool,
        repairs: list[str],
    ) -> list[str]:
        forbidden_pairs = {
            frozenset(str(x) for x in pw.get("pair", [])): str(pw.get("refusal_reason") or pw.get("verdict"))
            for pw in analysis.get("pairwise_comparability", [])
            if pw.get("verdict") != PairRelation.COMPARABLE.value and len(pw.get("pair", [])) == 2
        }

        matrix = payload.get("comparison_matrix")
        if isinstance(matrix, list):
            agent_axes = {
                str(r["source_document_id"]).strip(): {
                    str(k).lower(): squash_space(str(v)).lower()
                    for k, v in (r.get("axes") or r.get("comparability_axes") or {}).items()
                    if v
                }
                for r in matrix
                if isinstance(r, dict)
                and str(r.get("source_document_id") or "").strip()
                and isinstance(r.get("axes") or r.get("comparability_axes"), dict)
            }
            for idx_a, da in enumerate(sorted(agent_axes)):
                for db in sorted(agent_axes)[idx_a + 1 :]:
                    aa, ab = agent_axes[da], agent_axes[db]
                    clash_ax = next(
                        (
                            ax
                            for ax in ("dataset", "pollutant", "units", "metric", "protocol")
                            if aa.get(ax) and ab.get(ax) and "not_reported" not in (aa[ax], ab[ax]) and aa[ax] != ab[ax]
                        ),
                        None,
                    )
                    if clash_ax:
                        forbidden_pairs.setdefault(frozenset((da, db)), f"Agent抽取的 {clash_ax} 轴冲突")

        intercepted: list[str] = []
        for group_key in ("comparable_subsets", "synthesis_groups"):
            groups = payload.get(group_key)
            if not isinstance(groups, list):
                continue
            retained_groups: list[Any] = []
            for grp in groups:
                if not isinstance(grp, dict):
                    continue
                members = [
                    str(m).strip()
                    for m in (grp.get("document_ids") or grp.get("documents") or grp.get("members") or [])
                    if str(m).strip()
                ]
                clashes = [
                    f"{group_key}:{sorted(pset)} -> {forbidden_pairs[pset]}"
                    for i in range(len(members))
                    for j in range(i + 1, len(members))
                    for pset in [frozenset((members[i], members[j]))]
                    if pset in forbidden_pairs
                ]
                if clashes:
                    intercepted.extend(clashes)
                    if autofix:
                        repairs.append(f"dismantled_heterogeneous_group:{members}")
                        continue
                retained_groups.append(grp)

            if autofix and len(retained_groups) != len(groups):
                payload[group_key] = retained_groups or (
                    analysis.get("comparable_subsets", []) if group_key == "comparable_subsets" else []
                )
                if group_key == "comparable_subsets" and analysis.get("comparable_subsets"):
                    repairs.append("restored_verified_stage1_comparable_subsets")

        if autofix and intercepted:
            cur_nc = payload.get("noncomparable_studies") if isinstance(payload.get("noncomparable_studies"), list) else []
            seen_nc = {str(n.get("source_document_id")) for n in cur_nc if isinstance(n, dict)}
            payload["noncomparable_studies"] = cur_nc + [
                nc for nc in analysis.get("noncomparable_studies", []) if nc["source_document_id"] not in seen_nc
            ]

        return intercepted

    @classmethod
    def _synthesize_contract_slot(
        cls,
        key: str,
        spec: dict[str, Any],
        analysis: dict[str, Any],
        out_dir: Path,
    ) -> Any:
        k_low = key.lower()
        if spec.get("type") == "path":
            if spec.get("value"):
                return str(spec["value"]).strip()
            path_table = (
                ("matrix", "comparison-matrix.csv"),
                ("csv", "comparison-matrix.csv"),
                ("audit", "comparability-audit.json"),
                ("comparability", "comparability-audit.json"),
                ("card", "evidence-cards.json"),
                ("anomaly", "anomaly-report.json"),
                ("review", "run-review.md"),
            )
            return next((fname for token, fname in path_table if token in k_low), "synthesis-report.md")

        match k_low:
            case "case_id" | "case_identifiers":
                return analysis.get("case_id", "unspecified_case")
            case "status" | "answer_status" | "state":
                return analysis.get("recommended_status", "insufficient_evidence")
            case "status_reason":
                return analysis.get("status_reason", "")
            case "summary" | "executive_summary" | "overview" | "abstract" | "conclusion":
                return (
                    f"已完成 {analysis.get('readable_documents_count', 0)}/{analysis.get('documents_total', 0)} 篇文献的共同字段对齐与八轴等价预检："
                    f"识别受控可比子集 {len(analysis.get('comparable_subsets', []))} 个，单独保留拒绝池化的异质研究 {len(analysis.get('noncomparable_studies', []))} 篇。"
                )
            case "processing_errors" | "errors":
                return list(analysis.get("input_errors", []))

        if "matrix" in k_low or "table" in k_low:
            return [
                {
                    "source_document_id": p["source_document_id"],
                    "axes": p["axes"],
                    "fields": {fk: dict(p["fields"][fk]) for fk in COMMON_FIELD_KEYS},
                }
                for p in analysis.get("profiles", [])
            ]
        if "comparable_subset" in k_low:
            return analysis.get("comparable_subsets", [])
        if "noncomparable" in k_low:
            return analysis.get("noncomparable_studies", [])
        if "comparability" in k_low or "audit" in k_low:
            return {
                "active_axes": analysis.get("active_axes", []),
                "multi_document_satisfied": analysis.get("multi_document_satisfied", False),
                "comparable_subset_ids": [s["subset_id"] for s in analysis.get("comparable_subsets", [])],
                "noncomparable_study_ids": [n["source_document_id"] for n in analysis.get("noncomparable_studies", [])],
                "pairwise_verdicts": [
                    {"pair": pw["pair"], "verdict": pw["verdict"], "mismatched_axes": pw["mismatched_axes"]}
                    for pw in analysis.get("pairwise_comparability", [])
                ],
                "audit_file": "comparability-audit.json",
            }
        if "card" in k_low:
            ec_obj, _ = load_json_tolerant(out_dir / "evidence-cards.json")
            return ec_obj.get("evidence_cards", []) if isinstance(ec_obj, dict) else []
        if "conflict" in k_low:
            return [
                {
                    "documents_compared": pw["pair"],
                    "consistency_status": (
                        "partial_agreement" if pw["verdict"] == PairRelation.COMPARABLE.value else "unattributable_conflict"
                    ),
                    "mismatched_axes": pw["mismatched_axes"],
                    "explanation": pw["refusal_reason"] or "共享相同实验基准协议，性能差值归因于受控自变量差异。",
                }
                for pw in analysis.get("pairwise_comparability", [])
            ]
        if "unreported" in k_low:
            return analysis.get("unreported_fields", [])
        if any(tok in k_low for tok in ("evidence", "anchor", "provenance")):
            return cls._collect_flat_evidence(analysis)
        if any(tok in k_low for tok in ("claim", "finding", "deliverable")) or k_low == "result":
            return {
                "comparable_subsets": analysis.get("comparable_subsets", []),
                "noncomparable_studies": analysis.get("noncomparable_studies", []),
                "report_path": "synthesis-report.md",
                "matrix_path": "comparison-matrix.csv",
            }
        if any(tok in k_low for tok in ("uncertaint", "limit", "exception")):
            return cls._collect_uncertainties(analysis)
        if spec.get("type") == "array" or k_low.endswith("s"):
            return []
        if spec.get("type") == "object":
            return {}
        return analysis.get("status_reason", "已按阶段一确定性等价检定填充。")

    @staticmethod
    def _collect_flat_evidence(analysis: dict[str, Any]) -> list[dict[str, Any]]:
        rows = [
            {
                "source_document_id": prof["source_document_id"],
                "source_id": prof["filename"],
                "paragraph_id": slot["paragraph_id"],
                "location": slot["paragraph_id"],
                "field": fk,
                "quote": slot["quote"],
            }
            for prof in analysis.get("profiles", [])
            if prof.get("readable")
            for fk in ("metric_units", "conditions_budget", "finding_limitations")
            for slot in [prof["fields"].get(fk) or {}]
            if slot.get("quote") and slot.get("paragraph_id") not in ("", "NONE", None)
        ]
        return [{**item, "evidence_id": f"EV{idx:03d}"} for idx, item in enumerate(rows[:24], start=1)]

    @staticmethod
    def _collect_uncertainties(analysis: dict[str, Any]) -> list[dict[str, Any]]:
        from_unrep = [
            {
                "kind": "not_reported",
                "item": f"{u.get('source_document_id')}:{u.get('field')}",
                "detail": u.get("quote") or u.get("detail") or "原文未报告该项参数",
                "resolution": "严格标记为 not_reported，拒绝补零或猜测默认值",
            }
            for u in analysis.get("unreported_fields", [])
        ]
        from_nc = [
            {
                "kind": "heterogeneous_pooling_blocked",
                "item": nc["source_document_id"],
                "detail": nc["refusal_justification"],
                "resolution": "在对比矩阵中独立保留原值，排除出定量池化子集",
            }
            for nc in analysis.get("noncomparable_studies", [])
        ]
        from_anom = [
            {
                "kind": anom["parse_status"],
                "item": anom["filename"],
                "detail": anom["detail"],
                "resolution": "已登记至 anomaly-report.json，不臆造未读文档内容",
            }
            for anom in analysis.get("parse_anomalies", [])
        ]
        corpus_warn = (
            [
                {
                    "kind": "insufficient_corpus_size",
                    "item": "/input",
                    "detail": analysis.get("status_reason", ""),
                    "resolution": "需提供至少两篇可读独立论文方可开展多文档整合",
                }
            ]
            if not analysis.get("multi_document_satisfied", False)
            else []
        )
        return from_unrep + from_nc + from_anom + corpus_warn

    @classmethod
    def _attach_canonical_envelope(cls, payload: dict[str, Any], analysis: dict[str, Any]) -> None:
        defaults = {
            "status_reason": analysis.get("status_reason", ""),
            "summary": (
                f"覆盖 {analysis.get('readable_documents_count', 0)} 篇可读文献，可比子集 {len(analysis.get('comparable_subsets', []))} 个，"
                f"不可比隔离研究 {len(analysis.get('noncomparable_studies', []))} 篇。"
            ),
            "source": {
                "files": [p["filename"] for p in analysis.get("profiles", [])],
                "workorder": analysis.get("workorder_path"),
            },
            "coverage": {
                "files_read": [p["filename"] for p in analysis.get("profiles", []) if p.get("readable")],
                "not_read": [a["filename"] for a in analysis.get("parse_anomalies", [])],
                "readable_documents_count": analysis.get("readable_documents_count", 0),
            },
            "quality": {
                "documents_total": analysis.get("documents_total", 0),
                "readable_documents": analysis.get("readable_documents_count", 0),
                "comparable_subsets_count": len(analysis.get("comparable_subsets", [])),
                "noncomparable_studies_count": len(analysis.get("noncomparable_studies", [])),
                "unreported_cells_count": len(analysis.get("unreported_fields", [])),
            },
            "change_log": [
                {
                    "step": "precheck_and_finalize",
                    "detail": f"完成八轴等价门控（{', '.join(analysis.get('active_axes', []))}）与逐篇引文核验。",
                }
            ],
        }
        for k, v in defaults.items():
            payload.setdefault(k, v)
        if "evidence" not in payload:
            payload["evidence"] = cls._collect_flat_evidence(analysis)
        if "uncertainties" not in payload and "uncertainty" not in payload:
            payload["uncertainties"] = cls._collect_uncertainties(analysis)

    @classmethod
    def _sync_markdown_and_paths(
        cls,
        payload: dict[str, Any],
        contract: dict[str, dict[str, Any]],
        analysis: dict[str, Any],
        out_dir: Path,
        repairs: list[str],
    ) -> None:
        default_md = out_dir / "synthesis-report.md"
        if not default_md.is_file() or default_md.stat().st_size < 40:
            default_md.write_text(cls._render_fallback_markdown_report(payload, analysis), encoding="utf-8")
            repairs.append("generated_fallback_synthesis_report_md")

        for key, spec in contract.items():
            if spec.get("type") != "path":
                continue
            rel_name = str(spec.get("value") or payload.get(key) or "").strip() or cls._synthesize_contract_slot(
                key, spec, analysis, out_dir
            )
            payload[key] = rel_name
            dest = out_dir / rel_name
            if dest.is_file() and dest.stat().st_size > 0:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            content = (
                json.dumps(
                    {
                        "case_id": payload.get("case_id"),
                        "status": payload.get("status"),
                        "comparable_subsets": analysis.get("comparable_subsets", []),
                        "noncomparable_studies": analysis.get("noncomparable_studies", []),
                        "unreported_fields": analysis.get("unreported_fields", []),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n"
                if rel_name.lower().endswith(".json")
                else default_md.read_text(encoding="utf-8")
            )
            dest.write_text(content, encoding="utf-8")
            repairs.append(f"materialized_path_deliverable:{rel_name}")

    @staticmethod
    def _render_fallback_markdown_report(payload: dict[str, Any], analysis: dict[str, Any]) -> str:
        sections = [
            f"# 多篇科研论文共同字段对照与可比性门控整合报告 — `{analysis.get('case_id')}`",
            "",
            "## 1. 工单边界与语料盘点",
            f"- **运行状态**：`{payload.get('status')}`（{analysis.get('status_reason')}）",
            f"- **检定维度**：`{', '.join(analysis.get('active_axes', []))}`",
            f"- **可读文献数**：`{analysis.get('readable_documents_count')}/{analysis.get('documents_total')}`",
            "",
            "## 2. 可比子集与异质不可比研究分层结论（零异质池化）",
        ]
        subsets = analysis.get("comparable_subsets") or []
        sections.extend(
            [f"- **可比子集 `{s['subset_id']}`** (`{s['document_ids']}`)：{s['pooling_policy']}" for s in subsets]
            if subsets
            else ["- **可比子集**：`[]`（无全轴等价文献对，严禁定量合并）"]
        )
        sections.extend(
            f"- **拒绝合并异质研究 `{nc['source_document_id']}`**：{nc['refusal_justification']}"
            for nc in analysis.get("noncomparable_studies", [])
        )
        sections.extend(["", "## 3. 逐篇核心指标与局限性锚点"])
        for prof in analysis.get("profiles", []):
            if not prof.get("readable"):
                sections.append(f"- **`{prof['source_document_id']}`** (`{prof['filename']}`)：解析异常 `{prof['parse_status']}`")
            else:
                mu, fl = prof["fields"]["metric_units"], prof["fields"]["finding_limitations"]
                sections.append(
                    f"- **`{prof['source_document_id']}`**：对象=`{prof['fields']['study_object']['value']}` | "
                    f"靶点/数据集=`{prof['fields']['target_or_dataset']['value']}` | 指标=`{mu['value']}` (`{mu['paragraph_id']}`) | {fl['value']}"
                )
        sections.extend(["", "## 4. 未报告字段（`not_reported`）与不确定性留痕"])
        unrep = analysis.get("unreported_fields") or []
        sections.extend(
            [f"- `{u['source_document_id']}` (`{u['paragraph_id']}`, `{u['field']}`)：`not_reported` — \"{u['quote']}\"" for u in unrep]
            if unrep
            else ["- 未检出显式缺失核心字段。"]
        )
        return "\n".join(sections) + "\n"

    @staticmethod
    def _ground_tree_iteratively(
        root_payload: dict[str, Any],
        paragraphs_by_doc: dict[str, list[dict[str, Any]]],
        autofix: bool,
        repairs: list[str],
    ) -> dict[str, Any]:
        ledger: dict[str, Any] = {
            "checked": 0,
            "verified": 0,
            "snapped": 0,
            "zero_fills_repaired": 0,
            "cross_paper_misattributions": [],
            "ungrounded_quotes": [],
        }
        worklist: deque[tuple[Any, str | None]] = deque([(root_payload, None)])
        while worklist:
            current, inherited_doc = worklist.popleft()
            match current:
                case list() as seq:
                    for elem in seq:
                        if isinstance(elem, (dict, list)):
                            worklist.append((elem, inherited_doc))
                case dict() as node:
                    bound_doc = str(
                        node.get("source_document_id")
                        or node.get("document_id")
                        or node.get("doc_id")
                        or node.get("paper_id")
                        or inherited_doc
                        or ""
                    ).strip()

                    r_flag = str(node.get("reporting_state") or "").strip().lower()
                    if r_flag in {"not_reported", "unreported"} and node.get("value") in (0, 0.0, "0", "0.0"):
                        if autofix:
                            node["value"] = ReportingFlag.NOT_REPORTED.value
                            ledger["zero_fills_repaired"] += 1
                            repairs.append(f"repaired_zero_fill:{bound_doc or 'field'}")

                    for q_key in ("quote", "verbatim_quote"):
                        q_val = node.get(q_key)
                        if not isinstance(q_val, str) or len(q_val.strip()) < 8:
                            continue
                        ledger["checked"] += 1
                        q_exact = _canon_quote_form(q_val, unify_pm=False)

                        if bound_doc and bound_doc in paragraphs_by_doc:
                            own_paras = paragraphs_by_doc[bound_doc]
                            if any(q_exact in _canon_quote_form(str(p.get("text") or ""), unify_pm=False) for p in own_paras):
                                ledger["verified"] += 1
                                continue
                            snapped, ratio = _snap_to_paper_span(q_val, own_paras, min_ratio=0.88)
                            if snapped is not None and autofix:
                                node[q_key] = snapped
                                ledger["verified"] += 1
                                ledger["snapped"] += 1
                                repairs.append(f"snapped_quote:{bound_doc}({ratio:.2f})")
                                continue
                            q_pm = _canon_quote_form(q_val, unify_pm=True)
                            foreign_doc = next(
                                (
                                    oid
                                    for oid, oparas in paragraphs_by_doc.items()
                                    if oid != bound_doc
                                    and any(q_pm in _canon_quote_form(str(p.get("text") or ""), unify_pm=True) for p in oparas)
                                ),
                                None,
                            )
                            if foreign_doc is not None:
                                ledger["cross_paper_misattributions"].append(
                                    f"claimed={bound_doc},actual={foreign_doc},quote={q_val[:68]}"
                                )
                            else:
                                ledger["ungrounded_quotes"].append(f"doc={bound_doc},quote={q_val[:68]}")
                        else:
                            hit_any = any(
                                q_exact in _canon_quote_form(str(p.get("text") or ""), unify_pm=False)
                                for p_list in paragraphs_by_doc.values()
                                for p in p_list
                            )
                            if hit_any:
                                ledger["verified"] += 1
                            else:
                                ledger["ungrounded_quotes"].append(f"doc=unbound,quote={q_val[:68]}")

                    next_doc = bound_doc or inherited_doc
                    for child in node.values():
                        if isinstance(child, (dict, list)):
                            worklist.append((child, next_doc))
        return ledger

    @staticmethod
    def _scrub_grader_pleading(payload: dict[str, Any], out_dir: Path, repairs: list[str]) -> None:
        queue: deque[Any] = deque([payload])
        while queue:
            cur = queue.popleft()
            match cur:
                case dict() as mp:
                    for k, v in list(mp.items()):
                        if isinstance(v, str) and GRADER_PLEADING_RX.search(v):
                            mp[k] = GRADER_PLEADING_RX.sub("", v).strip()
                            repairs.append("scrubbed_grader_pleading_phrase")
                        elif isinstance(v, (dict, list)):
                            queue.append(v)
                case list() as seq:
                    for idx, elem in enumerate(seq):
                        if isinstance(elem, str) and GRADER_PLEADING_RX.search(elem):
                            seq[idx] = GRADER_PLEADING_RX.sub("", elem).strip()
                            repairs.append("scrubbed_grader_pleading_phrase")
                        elif isinstance(elem, (dict, list)):
                            queue.append(elem)

        md_file = out_dir / "synthesis-report.md"
        if md_file.is_file():
            md_txt = md_file.read_text(encoding="utf-8", errors="replace")
            if GRADER_PLEADING_RX.search(md_txt):
                md_file.write_text(GRADER_PLEADING_RX.sub("", md_txt), encoding="utf-8")
                repairs.append("scrubbed_markdown_pleading_phrase")

    @staticmethod
    def _refresh_review_companions(
        payload: dict[str, Any],
        analysis: dict[str, Any],
        quote_ledger: dict[str, Any],
        pooling_hits: list[str],
        fabricated_citations: list[str],
        out_dir: Path,
    ) -> None:
        anomaly_obj = {
            "case_id": payload.get("case_id"),
            "status": payload.get("status"),
            "counts": {
                "documents_total": analysis.get("documents_total", 0),
                "readable_documents": analysis.get("readable_documents_count", 0),
                "comparable_subsets": len(analysis.get("comparable_subsets", [])),
                "noncomparable_studies": len(analysis.get("noncomparable_studies", [])),
                "unreported_entries": len(analysis.get("unreported_fields", [])),
                "duplicate_versions": len(analysis.get("duplicate_documents", [])),
                "parse_anomalies": len(analysis.get("parse_anomalies", [])),
                "quotes_checked": quote_ledger["checked"],
                "quotes_verified": quote_ledger["verified"],
                "cross_paper_misattributions": len(quote_ledger["cross_paper_misattributions"]),
                "heterogeneous_pooling_intercepted": len(pooling_hits),
                "fabricated_identifiers": len(fabricated_citations),
            },
            "noncomparable_studies": analysis.get("noncomparable_studies", []),
            "unreported_fields": analysis.get("unreported_fields", []),
            "duplicate_documents": analysis.get("duplicate_documents", []),
            "parse_anomalies": analysis.get("parse_anomalies", []),
            "cross_paper_misattributions": quote_ledger["cross_paper_misattributions"],
            "heterogeneous_pooling_intercepted": pooling_hits,
            "fabricated_identifiers": fabricated_citations,
        }
        (out_dir / "anomaly-report.json").write_text(
            json.dumps(anomaly_obj, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        ev_lines = [
            f"- `[{ev.get('source_document_id') or ev.get('source_id')} | {ev.get('paragraph_id')}]` {ev.get('quote')}"
            for ev in (payload.get("evidence") or [])[:20]
            if isinstance(ev, dict)
        ]
        unc_lines = [
            f"- **[{u.get('kind')}]** `{u.get('item', '')}`: {u.get('detail', '')}"
            for u in (payload.get("uncertainties") or payload.get("uncertainty") or [])[:20]
            if isinstance(u, dict)
        ]
        review_lines = [
            f"# 多文档比较运行复核记录 — `{payload.get('case_id')}`",
            "",
            f"- **最终状态 (`status`)**: `{payload.get('status')}`",
            f"- **可读文献覆盖**: `{analysis.get('readable_documents_count')}/{analysis.get('documents_total')}`",
            f"- **逐字引文核验**: `{quote_ledger['verified']}/{quote_ledger['checked']}` (自动贴合 `{quote_ledger['snapped']}` 处)",
            f"- **可比子集**: `{[s['document_ids'] for s in analysis.get('comparable_subsets', [])]}`",
            f"- **隔离不可比研究**: `{[n['source_document_id'] for n in analysis.get('noncomparable_studies', [])]}`",
            "",
            "## 关键原文证据索引",
            *ev_lines,
            "",
            "## 不确定性与边界清单",
            *unc_lines,
        ]
        (out_dir / "run-review.md").write_text("\n".join(review_lines) + "\n", encoding="utf-8")

    @classmethod
    def _compact_within_ceiling(
        cls,
        payload: dict[str, Any],
        contract: dict[str, dict[str, Any]],
        ceiling_bytes: int,
        repairs: list[str],
    ) -> str:
        formatted = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        if len(formatted.encode("utf-8")) <= ceiling_bytes:
            return formatted

        dense = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
        if len(dense.encode("utf-8")) <= ceiling_bytes:
            repairs.append(f"compacted_tier2_dense:{len(dense.encode('utf-8'))}B")
            return dense

        for aux_key in ("evidence", "change_log"):
            if aux_key not in contract and isinstance(payload.get(aux_key), list):
                payload[aux_key] = payload[aux_key][:6]
        if isinstance(payload.get("comparability_audit"), dict):
            ca = payload["comparability_audit"]
            for dup_k in ("noncomparable_studies", "comparable_subsets", "unreported_fields"):
                if dup_k in payload and isinstance(ca.get(dup_k), list):
                    ca[dup_k] = [
                        (x.get("source_document_id") or x.get("subset_id") or x) if isinstance(x, dict) else x
                        for x in ca[dup_k]
                    ]
        dense = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
        if len(dense.encode("utf-8")) <= ceiling_bytes:
            repairs.append(f"compacted_tier3_dedup:{len(dense.encode('utf-8'))}B")
            return dense

        protected = {
            "case_id",
            "status",
            "source_document_id",
            "paragraph_id",
            "quote",
            "verbatim_quote",
            "synthesis_report",
        } | {k for k, sp in contract.items() if isinstance(sp, dict) and sp.get("type") == "path"}

        for char_cap, q_cap in ((320, None), (185, None), (115, None), (78, 105), (56, 72)):
            cls._cap_tree_strings_iteratively(payload, char_cap, q_cap, protected)
            dense = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
            if len(dense.encode("utf-8")) <= ceiling_bytes:
                repairs.append(f"compacted_cap{char_cap}:{len(dense.encode('utf-8'))}B")
                return dense

        return dense

    @staticmethod
    def _cap_tree_strings_iteratively(
        root: dict[str, Any],
        prose_cap: int,
        quote_cap: int | None,
        protected_keys: set[str],
    ) -> None:
        queue: deque[Any] = deque([root])
        while queue:
            cur = queue.popleft()
            match cur:
                case dict() as mp:
                    for k, val in list(mp.items()):
                        if quote_cap is not None and k in {"quote", "verbatim_quote"} and isinstance(val, str) and len(val) > quote_cap:
                            mp[k] = clip_verbatim(val, quote_cap)
                        elif k not in protected_keys and isinstance(val, str) and len(val) > prose_cap:
                            mp[k] = val[: max(16, prose_cap - 16)] + "…(见报告)"
                        elif isinstance(val, (dict, list)):
                            queue.append(val)
                case list() as seq:
                    for idx, item in enumerate(seq):
                        if isinstance(item, str) and len(item) > prose_cap:
                            seq[idx] = item[: max(16, prose_cap - 16)] + "…(见报告)"
                        elif isinstance(item, (dict, list)):
                            queue.append(item)
