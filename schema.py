"""
schema.py -- trace-scan contract types for the GAPB toy.

TWO KINDS OF TYPES IN THIS FILE, clearly separated:

(A) REAL IMPORTS from the actual future-agi codebase (NOT mirrored):
    `SpanData`, `TraceData`, `ClusterableIssue` are imported directly from
    futureagi/tracer/types/scan_types.py. That module is a plain-dataclass
    module -- no Django model registration happens at class-definition
    time. Its only external deps are `django.conf.settings` (a lazy proxy,
    only evaluated inside `TraceInputData.kevinified_text`, which this toy
    never touches) and `structlog` (just a logger). So it imports cleanly
    once `django` + `structlog` are installed -- NO `django.setup()` /
    app registry / DB needed. Verified by actually running this import
    (see README "Future AGI 계약을 어떻게 인프라로 썼는가").

(B) MIRRORED dataclasses (there is nothing to import -- these types do not
    exist in scan_types.py): `ScanResult`, `ScanMeta`, `KeyMoment`.
    Inferred from the attribute-access pattern inside `write_scan_results()`
    in futureagi/tracer/queries/trace_scanner.py (it reads: result.trace_id,
    result.error, result.has_issues, result.key_moments[i].kevinified/
    .verbatim, result.meta.tools_called/.tools_available/.turn_count,
    result.issues[i].category/.group/.fix_layer/.confidence/.brief). The
    real `agentic_eval.ScanResult` source was not available to read
    directly, so this remains a best-effort structural mirror, not a
    verbatim copy.

    `FIX_LAYERS` / `CONFIDENCE_LEVELS` are also mirrored plain string
    tuples. The real `ScanIssueConfidence` (Django `TextChoices`) and
    `TraceScanIssue` (Django Model) live in tracer/models/trace_scan.py --
    a Django MODEL module, not scan_types.py -- and importing a Django
    Model class requires the full app registry to be populated
    (`django.setup()` walks `INSTALLED_APPS` and calls `AppConfig.ready()`
    for each). That was attempted and abandoned; see README "DB write"
    section for the exact cascading-dependency evidence
    (tracer -> accounts -> model_hub -> ...).

WHY `ClusterableIssue` STANDS IN FOR `TraceScanIssue` HERE: this toy uses
`ClusterableIssue` (real import) as its in-pipeline Issue type instead of
`TraceScanIssue` (Django model, not importable standalone), because
`ClusterableIssue` carries the *same five diagnostic fields* (category,
group, fix_layer, brief, confidence) plus the identifiers (issue_id,
trace_id, project_id) needed to eventually construct a `TraceScanIssue` row
-- and it is a real, actually-importable symbol from the real codebase.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from typing import List, Optional

# --- make the real future-agi package importable ---------------------------
# No hardcoded path: every reviewer clones future-agi to a different location,
# so the path to the checkout is read from an environment variable, not
# baked into source. See README "Setup" for how to set this.
FUTURE_AGI_ROOT = os.environ.get("FUTURE_AGI_ROOT")

if not FUTURE_AGI_ROOT:
    raise ImportError(
        "FUTURE_AGI_ROOT is not set. Set FUTURE_AGI_ROOT to your local "
        "future-agi/futureagi path (the dir containing tracer/), e.g.:\n"
        "  export FUTURE_AGI_ROOT=/path/to/future-agi/futureagi\n"
        "See README 'Setup' for the full reproduction steps."
    )

if not os.path.isdir(os.path.join(FUTURE_AGI_ROOT, "tracer")):
    raise ImportError(
        f"FUTURE_AGI_ROOT={FUTURE_AGI_ROOT!r} does not contain a 'tracer/' "
        "directory. Point it at the future-agi/futureagi checkout (the dir "
        "containing tracer/), e.g.:\n"
        "  export FUTURE_AGI_ROOT=/path/to/future-agi/futureagi"
    )

if FUTURE_AGI_ROOT not in sys.path:
    sys.path.insert(0, FUTURE_AGI_ROOT)

try:
    # (A) REAL IMPORT -- not mirrored. See module docstring above.
    from tracer.types.scan_types import ClusterableIssue, SpanData, TraceData
except ImportError as exc:  # pragma: no cover - environment guidance only
    raise ImportError(
        "Could not import tracer.types.scan_types from the real future-agi "
        "checkout. This toy requires `django` + `structlog` installed into "
        "a venv (see README) and FUTURE_AGI_ROOT pointing at a valid "
        f"future-agi/futureagi checkout (currently {FUTURE_AGI_ROOT!r}). "
        "Run with `.venv/bin/python demo.py`, NOT the system python3."
    ) from exc

__all__ = [
    "SpanData",
    "TraceData",
    "ClusterableIssue",
    "CONFIDENCE_LEVELS",
    "FIX_LAYERS",
    "KeyMoment",
    "ScanMeta",
    "ScanResult",
    "make_issue",
]


# --- (B) MIRRORED: not present in scan_types.py -----------------------------

# futureagi/tracer/models/trace_scan.py: ScanIssueConfidence (TextChoices)
CONFIDENCE_LEVELS = ("H", "M", "L")  # HIGH / MEDIUM / LOW

# futureagi/tracer/models/trace_scan.py: TraceScanIssue.fix_layer help_text
FIX_LAYERS = ("Tools", "Prompt", "Orchestration", "Guardrails")


@dataclass
class KeyMoment:
    """Mirrored -- inferred from write_scan_results(): km.kevinified / km.verbatim."""

    kevinified: str
    verbatim: str


@dataclass
class ScanMeta:
    """Mirrored -- inferred from write_scan_results(): result.meta.tools_called /
    .tools_available / .turn_count. In the real system this lives on
    TraceScanResult.meta, a JSONField sibling of the span tree -- not a
    field of TraceData -- which is why it stays a separate object here
    too, passed alongside a TraceData rather than merged into it."""

    tools_called: List[str] = field(default_factory=list)
    tools_available: List[str] = field(default_factory=list)
    turn_count: int = 0


@dataclass
class ScanResult:
    """Mirrored -- the shape write_scan_results() consumes, one per trace.

    result.issues is a list of the REAL ClusterableIssue type (A), even
    though ScanResult itself is mirrored (B) -- the two are independent
    provenance questions.
    """

    trace_id: str
    has_issues: bool = False
    issues: List[ClusterableIssue] = field(default_factory=list)
    key_moments: List[KeyMoment] = field(default_factory=list)
    meta: ScanMeta = field(default_factory=ScanMeta)
    error: Optional[str] = None


def make_issue(
    *,
    issue_id: str,
    trace_id: str,
    project_id: str,
    category: str,
    group: str,
    fix_layer: str,
    brief: str,
    confidence: str,
) -> ClusterableIssue:
    """Construct a real `ClusterableIssue` with this toy's own validation
    against the mirrored FIX_LAYERS / CONFIDENCE_LEVELS constants (the real
    dataclass itself has no __post_init__ validation)."""
    if confidence not in CONFIDENCE_LEVELS:
        raise ValueError(f"confidence must be one of {CONFIDENCE_LEVELS}, got {confidence!r}")
    if fix_layer not in FIX_LAYERS:
        raise ValueError(f"fix_layer must be one of {FIX_LAYERS}, got {fix_layer!r}")
    return ClusterableIssue(
        issue_id=issue_id,
        trace_id=trace_id,
        project_id=project_id,
        category=category,
        group=group,
        fix_layer=fix_layer,
        brief=brief,
        confidence=confidence,
    )
