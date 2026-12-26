#!/usr/bin/env python3
"""Unified CLI for DuoWen Equivalence-Gated Multi-Paper Comparison Workbench."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SCRIPT_HOME = Path(__file__).resolve().parent
if str(SCRIPT_HOME) not in sys.path:
    sys.path.insert(0, str(SCRIPT_HOME))

from duowen_gate.corpus_harvester import CorpusHarvester
from duowen_gate.deliverable_weaver import DeliverableWeaver
from duowen_gate.equivalence_partitioner import EquivalencePartitioner
from duowen_gate.selftest_suite import execute_safe_oneshot, run_offline_selftest


def main(argv: list[str] | None = None) -> int:
    tokens = list(sys.argv[1:] if argv is None else argv)
    if "--selftest" in tokens:
        return run_offline_selftest(SCRIPT_HOME.parent)

    if tokens and tokens[0] in {"precheck", "finalize"}:
        subcmd = tokens[0]
        parser = argparse.ArgumentParser(prog=f"run_skill.py {subcmd}")
        parser.add_argument("--input", type=Path, required=True)
        parser.add_argument("--work", type=Path, required=True)
        parser.add_argument("--output", "--out", dest="output", type=Path, required=True)
        if subcmd == "finalize":
            parser.add_argument("--autofix", action="store_true")
        parsed = parser.parse_args(tokens[1:])

        if subcmd == "precheck":
            bundle = CorpusHarvester.harvest_workspace(parsed.input)
            analysis = EquivalencePartitioner.analyze_bundle(bundle)
            summary = EquivalencePartitioner.emit_stage1_files(bundle, analysis, parsed.work, parsed.output)
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0

        report = DeliverableWeaver.finalize_outputs(
            parsed.input,
            parsed.work,
            parsed.output,
            autofix=bool(parsed.autofix),
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    fallback_parser = argparse.ArgumentParser(description="DuoWen three-state safe runner")
    fallback_parser.add_argument("--input", type=Path, default=None)
    fallback_parser.add_argument("--case", type=Path, default=None)
    fallback_parser.add_argument("--output", "--out", dest="output", type=Path, default=Path("/app/output"))
    fallback_parser.add_argument("--selftest", action="store_true")
    opts = fallback_parser.parse_args(tokens)
    if opts.selftest:
        return run_offline_selftest(SCRIPT_HOME.parent)
    source = opts.input if opts.input is not None else (opts.case if opts.case is not None else Path("/input"))
    return execute_safe_oneshot(source, opts.output)


if __name__ == "__main__":
    raise SystemExit(main())
