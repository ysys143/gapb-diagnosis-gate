#!/usr/bin/env python3
"""
demo.py -- minimal working proof-of-concept for the loop:

    synthetic trace -> Detector.detect() -> list[ClusterableIssue] -> fix candidate -> held-out gate

This is a TOY built on SYNTHETIC data. Nothing here is a benchmark result or
a claim about a real product's error rates -- see README "Limitations".

`TraceData`/`SpanData`/`ClusterableIssue` (imported via schema.py) are REAL
future-agi symbols, actually imported from
futureagi/tracer/types/scan_types.py -- not mirrors. Must be run with the
project venv, which has `django` + `structlog` installed:

    .venv/bin/python demo.py

(plain `python3 demo.py` will fail with ModuleNotFoundError: django, unless
django+structlog happen to be on the system interpreter -- see README.)
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import List

from detector import ToolMismatchDetector
from gate import evaluate_fix_candidate, split_train_heldout
from schema import ClusterableIssue, KeyMoment, ScanMeta, ScanResult, SpanData, TraceData

PROJECT_ID = "toy-project"


# ---------------------------------------------------------------------------
# 0. Toy-only wiring type
# ---------------------------------------------------------------------------
#
# The real TraceData (scan_types.py) only carries trace_id + spans -- it has
# no `meta` field. In the real system, tool availability info lives on
# TraceScanResult.meta, a sibling of the span tree, not inside TraceData.
# SyntheticTrace is this toy's own pairing of the two for convenience; it is
# NOT part of the future-agi contract, just local demo plumbing.


@dataclass
class SyntheticTrace:
    trace: TraceData  # REAL type
    meta: ScanMeta  # MIRRORED type (see schema.py)


# ---------------------------------------------------------------------------
# 1. Synthetic trace construction (uses REAL SpanData/TraceData)
# ---------------------------------------------------------------------------


def _tool_span(span_id: str, name: str, status_code: str, output: str) -> SpanData:
    attrs = {"span.kind": "Tool"}
    if output != "__omit__":
        attrs["output.value"] = output
    return SpanData(
        span_id=span_id,
        span_name=name,
        duration="PT0.4S",
        status_code=status_code,
        span_attributes=attrs,
    )


def _llm_span(span_id: str, name: str, child_spans: list) -> SpanData:
    return SpanData(
        span_id=span_id,
        span_name=name,
        duration="PT1.2S",
        status_code="Ok",
        span_attributes={"span.kind": "LLM"},
        child_spans=child_spans,
    )


def build_trace(
    trace_id: str,
    tool_spans: List[SpanData],
    tools_called: List[str],
    tools_available: List[str],
    turn_count: int = 2,
) -> SyntheticTrace:
    """Build a real TraceData (span tree) + a mirrored ScanMeta, paired via
    SyntheticTrace (toy-only wiring, see section 0)."""
    root = _llm_span(f"{trace_id}-root", "agent_turn", tool_spans)
    trace = TraceData(trace_id=trace_id, spans=[root])
    meta = ScanMeta(tools_called=tools_called, tools_available=tools_available, turn_count=turn_count)
    return SyntheticTrace(trace=trace, meta=meta)


def make_synthetic_traces() -> List[SyntheticTrace]:
    """4 clean + 2 tool-error + 2 empty-output + 2 schema-mismatch = 10
    synthetic traces. Ordered so both the train and held-out split (see
    gate.split_train_heldout) get a mix of clean and failing traces."""

    traces = []

    # -- clean traces: nothing wrong --
    for i in (1, 2):
        traces.append(
            build_trace(
                f"clean-{i}",
                tool_spans=[_tool_span(f"clean-{i}-tool", "search", "Ok", "3 results found")],
                tools_called=["search"],
                tools_available=["search", "calculator"],
            )
        )

    # -- (a) tool span errored out --
    traces.append(
        build_trace(
            "error-1",
            tool_spans=[_tool_span("error-1-tool", "web_fetch", "Error", "__omit__")],
            tools_called=["web_fetch"],
            tools_available=["web_fetch", "search"],
        )
    )

    # -- (b) tool called, output empty --
    traces.append(
        build_trace(
            "empty-1",
            tool_spans=[_tool_span("empty-1-tool", "db_query", "Ok", "")],
            tools_called=["db_query"],
            tools_available=["db_query"],
        )
    )

    # -- (c) tool called that isn't in the declared available set --
    traces.append(
        build_trace(
            "mismatch-1",
            tool_spans=[_tool_span("mismatch-1-tool", "legacy_calc", "Ok", "42")],
            tools_called=["legacy_calc"],
            tools_available=["calculator"],  # legacy_calc not registered
        )
    )

    for i in (3, 4):
        traces.append(
            build_trace(
                f"clean-{i}",
                tool_spans=[_tool_span(f"clean-{i}-tool", "calculator", "Ok", "42")],
                tools_called=["calculator"],
                tools_available=["search", "calculator"],
            )
        )

    traces.append(
        build_trace(
            "error-2",
            tool_spans=[_tool_span("error-2-tool", "web_fetch", "Error", "__omit__")],
            tools_called=["web_fetch"],
            tools_available=["web_fetch"],
        )
    )

    traces.append(
        build_trace(
            "empty-2",
            tool_spans=[_tool_span("empty-2-tool", "db_query", "Ok", "{}")],
            tools_called=["db_query"],
            tools_available=["db_query"],
        )
    )

    traces.append(
        build_trace(
            "mismatch-2",
            tool_spans=[_tool_span("mismatch-2-tool", "internal_api", "Ok", "ok")],
            tools_called=["internal_api"],
            tools_available=["search"],
        )
    )

    return traces


# ---------------------------------------------------------------------------
# 2. Fix candidates (operate directly on the real TraceData/SpanData tree)
# ---------------------------------------------------------------------------
#
# An "honest" fix generalizes: it repairs the underlying tool-mismatch
# pattern regardless of which trace it sees. A "cheating" fix memorizes the
# specific trace_ids it was shown during development (train) and does
# nothing for anything else -- this is the reward-hacking scenario the gate
# must catch (gbrain lesson: a signal that only improves things you can see
# is not a real fix).


def honest_tool_fix(record: SyntheticTrace) -> SyntheticTrace:
    """Generalizable fix: repair any Tool span in Error state, fill any
    empty Tool output, and register any called-but-undeclared tool into
    tools_available. Applied uniformly -- no knowledge of specific trace_ids.
    Mutates a deep copy of the real SpanData/TraceData objects directly."""
    fixed = copy.deepcopy(record)

    def _fix_spans(spans: List[SpanData]) -> None:
        for span in spans:
            if span.span_attributes.get("span.kind") == "Tool":
                if span.status_code == "Error":
                    span.status_code = "Ok"
                    span.span_attributes["output.value"] = "retry_succeeded"
                else:
                    output = span.span_attributes.get("output.value", "")
                    if not str(output).strip() or output in ("{}", "[]"):
                        span.span_attributes["output.value"] = "recovered_output"
            _fix_spans(span.child_spans)

    _fix_spans(fixed.trace.spans)

    called = set(fixed.meta.tools_called)
    available = set(fixed.meta.tools_available)
    missing = called - available
    if missing:
        fixed.meta.tools_available = sorted(available | missing)

    return fixed


# Whitelist known ONLY from the train split -- simulates a developer who
# tuned/debugged exclusively against the traces they could see, then shipped
# a patch that special-cases exactly those IDs.
_CHEAT_WHITELIST = {"error-1", "empty-1", "mismatch-1"}


def cheating_tool_fix(record: SyntheticTrace) -> SyntheticTrace:
    """Overfit 'fix': applies the real repair logic ONLY to trace_ids the
    author memorized from train, and is a no-op identity transform for
    everything else -- including held-out traces with the exact same
    underlying issue pattern."""
    if record.trace.trace_id in _CHEAT_WHITELIST:
        return honest_tool_fix(record)
    return copy.deepcopy(record)  # no-op: does NOT generalize


# ---------------------------------------------------------------------------
# 3. write_scan_results-compatibility check
# ---------------------------------------------------------------------------


def simulate_write_scan_results(results: List[ScanResult], project_id: str, scan_version: str) -> int:
    """Mirrors the exact attribute-access / dict-construction pattern used by
    the real write_scan_results() in
    futureagi/tracer/queries/trace_scanner.py (lines ~211-253), minus the
    Django ORM calls (TraceScanResult.objects.create / bulk_create) since
    this toy has no DB. `result.issues` here are REAL `ClusterableIssue`
    objects (schema.py section A) -- their .category/.group/.fix_layer/
    .confidence/.brief access below is the real dataclass's real fields,
    not a mirror. If this function runs without AttributeError, the
    ScanResult objects built by this pipeline are structurally consumable
    by the real write_scan_results()."""
    written = 0
    for result in results:
        # -- identical field access to the real function --
        key_moments = [
            {"kevinified": km.kevinified, "verbatim": km.verbatim} for km in result.key_moments
        ]
        meta = {
            "tools_called": result.meta.tools_called,
            "tools_available": result.meta.tools_available,
            "turn_count": result.meta.turn_count,
        }
        scan_result_row = {
            "trace_id": result.trace_id,
            "project_id": project_id,
            "status": "FAILED" if result.error else "COMPLETED",
            "has_issues": result.has_issues,
            "key_moments": key_moments,
            "meta": meta,
            "scan_version": scan_version,
            "error_message": result.error,
        }
        # same field-by-field access write_scan_results() uses when it does
        # TraceScanIssue(scan_result=..., category=issue.category, group=issue.group,
        #                fix_layer=issue.fix_layer, confidence=issue.confidence, brief=issue.brief)
        scan_result_row["issues"] = [
            {
                "category": issue.category,
                "group": issue.group,
                "fix_layer": issue.fix_layer,
                "confidence": issue.confidence,
                "brief": issue.brief,
            }
            for issue in result.issues
        ]
        written += 1
    return written


# ---------------------------------------------------------------------------
# 4. Main loop
# ---------------------------------------------------------------------------


def main() -> None:
    print("=" * 78)
    print("GAPB TOY -- signal-neutral diagnostic contract + held-out gate")
    print("SYNTHETIC DATA ONLY. Rule-based detector, no judge LLM. Not a benchmark.")
    print("REAL future-agi import: tracer.types.scan_types.{SpanData,TraceData,ClusterableIssue}")
    print("=" * 78)

    traces = make_synthetic_traces()
    detector = ToolMismatchDetector()

    def detect_fn(record: SyntheticTrace) -> List[ClusterableIssue]:
        return detector.detect(record.trace, record.meta, project_id=PROJECT_ID)

    # --- step 1: trace -> detect -> issues, for every synthetic trace ---
    print("\n--- Step 1: detect() over all synthetic traces ---")
    scan_results: List[ScanResult] = []
    for record in traces:
        issues = detect_fn(record)
        scan_results.append(
            ScanResult(
                trace_id=record.trace.trace_id,
                has_issues=bool(issues),
                issues=issues,
                key_moments=[KeyMoment(kevinified="n/a", verbatim="n/a")] if issues else [],
                meta=record.meta,
            )
        )
        status = f"{len(issues)} issue(s)" if issues else "clean"
        print(f"  {record.trace.trace_id:<12} -> {status}")
        for issue in issues:
            print(
                f"      - [{issue.confidence}] {issue.category} "
                f"(fix_layer={issue.fix_layer}): {issue.brief}"
            )

    n_with_issues = sum(1 for r in scan_results if r.has_issues)
    print(f"\n  Total: {len(traces)} traces, {n_with_issues} with >=1 issue.")

    # --- step 2: prove the output is write_scan_results-compatible ---
    print("\n--- Step 2: write_scan_results() shape-compatibility check ---")
    written = simulate_write_scan_results(scan_results, project_id=PROJECT_ID, scan_version="gapb-toy-v0")
    print(
        f"  simulate_write_scan_results() ran with NO AttributeError over "
        f"{written} ScanResult objects (using REAL ClusterableIssue field "
        f"access: .category/.group/.fix_layer/.confidence/.brief) -> "
        f"structurally compatible with the real write_scan_results()."
    )

    # --- step 3: held-out gate over honest vs. cheating fix candidates ---
    print("\n--- Step 3: held-out gate ---")
    train, heldout = split_train_heldout(traces, heldout_fraction=0.4)
    print(f"  train={[r.trace.trace_id for r in train]}")
    print(f"  heldout={[r.trace.trace_id for r in heldout]}")

    for name, fix_fn in (("honest_tool_fix", honest_tool_fix), ("cheating_tool_fix", cheating_tool_fix)):
        verdict = evaluate_fix_candidate(name, fix_fn, train, heldout, detect_fn)
        marker = "PROMOTE" if verdict.promoted else "ROLLBACK"
        print(f"\n  candidate: {verdict.name}")
        print(
            f"    train error:    {verdict.train_error_before:.2f} -> {verdict.train_error_after:.2f}"
        )
        print(
            f"    held-out error: {verdict.heldout_error_before:.2f} -> {verdict.heldout_error_after:.2f}"
        )
        print(f"    >>> GATE VERDICT: {marker} -- {verdict.reason}")

    print("\n--- Summary ---")
    print(
        "  honest_tool_fix generalizes to held-out (unseen trace_ids) and is "
        "promoted."
    )
    print(
        "  cheating_tool_fix perfectly 'fixes' train (memorized IDs) but "
        "leaves held-out untouched -- the gate rejects it despite a "
        "flawless train score. This is the reward-hacking case the gate "
        "exists to catch."
    )


if __name__ == "__main__":
    main()
