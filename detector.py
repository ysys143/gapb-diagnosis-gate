"""
detector.py -- signal-neutral detector interface + first concrete detector.

Contract: any Detector.detect(trace: TraceData, meta: ScanMeta, *, project_id)
-> list[ClusterableIssue] can be plugged into the same pipeline (demo.py's
loop, gate.py's gating) without changing anything else. This is the
"signal-neutral diagnostic contract": the pipeline does not care *what kind*
of signal produced an issue -- tool mismatch, behavioral drift, evolution
regression, whatever -- only that it is a `ClusterableIssue` with
(category, group, fix_layer, confidence, brief).

`TraceData`, `SpanData`, `ClusterableIssue` here are the REAL types imported
in schema.py from futureagi/tracer/types/scan_types.py (see schema.py
docstring for the import verification) -- not mirrors. `detect()` calls the
real `TraceData.to_dict()` method to get the TRAIL-style span tree it walks.

Only ToolMismatchDetector is implemented (rule-based, no judge LLM -- see
README for why judge-based detection is deliberately avoided: it puts a
ceiling on precision that a hand-rolled rule check does not have for this
narrow signal). DriftDetector and EvolutionDetector are sketched below as
comments to show the interface accepts them unmodified; neither is
implemented -- out of scope for this toy.
"""

from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from typing import List

from schema import ClusterableIssue, ScanMeta, TraceData, make_issue


class Detector(ABC):
    """Signal-neutral detector interface.

    Any subclass takes the REAL `TraceData` (span tree) plus a `ScanMeta`
    (tools_called/tools_available/turn_count -- a sibling of the span tree,
    not part of TraceData itself, see schema.ScanMeta) and returns zero or
    more `ClusterableIssue` objects. The pipeline never inspects a
    detector's internals, only the issue list it emits.
    """

    @abstractmethod
    def detect(self, trace: TraceData, meta: ScanMeta, *, project_id: str) -> List[ClusterableIssue]:
        ...


class ToolMismatchDetector(Detector):
    """Rule-based tool/environment mismatch detector.

    Walks a trace's span tree (via the real TraceData.to_dict()) and flags
    three mismatch patterns, each a plain rule over span_attributes/meta --
    no LLM judge involved:

      (a) a Tool-kind span with status_code == "Error"
      (b) a Tool-kind span that was called but produced empty output
      (c) tools actually called are not a subset of tools declared available
          (meta.tools_called / meta.tools_available)
    """

    def detect(self, trace: TraceData, meta: ScanMeta, *, project_id: str) -> List[ClusterableIssue]:
        trace_dict = trace.to_dict()  # real TraceData.to_dict() call
        issues: List[ClusterableIssue] = []
        issues.extend(self._scan_spans(trace_dict.get("spans", []), trace.trace_id, project_id))
        issues.extend(self._scan_tool_availability(meta, trace.trace_id, project_id))
        return issues

    def _scan_spans(self, spans: list, trace_id: str, project_id: str) -> List[ClusterableIssue]:
        found: List[ClusterableIssue] = []
        for span in spans:
            attrs = span.get("span_attributes", {})
            is_tool = attrs.get("span.kind") == "Tool"

            if is_tool and span.get("status_code") == "Error":
                found.append(
                    make_issue(
                        issue_id=str(uuid.uuid4()),
                        trace_id=trace_id,
                        project_id=project_id,
                        category="Tool Error",
                        group="Tool Failures",
                        fix_layer="Tools",
                        confidence="H",
                        brief=f"Tool span '{span.get('span_name')}' returned status_code=Error",
                    )
                )
            elif is_tool:
                output = attrs.get("output.value", "")
                if not str(output).strip() or str(output).strip() in ("{}", "[]", "null", "None"):
                    found.append(
                        make_issue(
                            issue_id=str(uuid.uuid4()),
                            trace_id=trace_id,
                            project_id=project_id,
                            category="Empty Tool Output",
                            group="Tool Failures",
                            fix_layer="Tools",
                            confidence="M",
                            brief=f"Tool span '{span.get('span_name')}' returned an empty output",
                        )
                    )

            found.extend(self._scan_spans(span.get("child_spans", []), trace_id, project_id))
        return found

    def _scan_tool_availability(self, meta: ScanMeta, trace_id: str, project_id: str) -> List[ClusterableIssue]:
        called = set(meta.tools_called)
        available = set(meta.tools_available)
        missing = called - available
        if missing:
            return [
                make_issue(
                    issue_id=str(uuid.uuid4()),
                    trace_id=trace_id,
                    project_id=project_id,
                    category="Tool/Schema Mismatch",
                    group="Tool Failures",
                    fix_layer="Tools",
                    confidence="H",
                    brief=f"Called tool(s) not in declared availability: {sorted(missing)}",
                )
            ]
        return []


# --- Signal-neutral extension points (sketched, NOT implemented here) ------
#
# class DriftDetector(Detector):
#     """Would flag behavioral drift between two trace snapshots of the same
#     task (e.g. tool-call sequence diverging release-over-release). Same
#     detect(trace, meta, project_id=...) -> list[ClusterableIssue] contract;
#     a baseline trace would be supplied via the constructor, not via the
#     contract itself, so the pipeline still only ever calls .detect(...)."""
#     ...
#
# class EvolutionDetector(Detector):
#     """Would flag regressions introduced by a self-modifying/evolving
#     agent across generations -- feeds directly into gate.py's held-out
#     gate. Same detect(trace, meta, project_id=...) -> list[ClusterableIssue]
#     contract."""
#     ...
