"""
gate.py -- held-out gate for candidate fixes.

Splits a trace set into train/held-out. A "fix candidate" is a callable that
transforms a trace (simulating what a patched tool/prompt/orchestration layer
would have produced instead). The gate:

  1. Measures the error rate (fraction of traces with >= 1 Issue, per the
     supplied Detector) on train and held-out BEFORE the fix.
  2. Applies the fix candidate to both splits, re-runs the detector, and
     measures error rate AFTER.
  3. Promotes the fix only if the held-out error rate improves. Improvement
     measured on train alone is NOT sufficient.

Reward-hacking defense: a fix that overfits to the specific traces it was
tuned against (e.g. hardcoding behavior keyed on train trace_ids) but does
nothing for held-out unseen traces must be rejected. This directly encodes
the gbrain lesson -- a train-only (or local) reward signal is gameable;
promotion decisions must be based on held-out evidence only. demo.py
exercises exactly this: an "honest" fix that generalizes vs. a "cheating"
fix that memorizes train trace_ids, and shows the gate promoting the former
and rolling back the latter.

This module is deliberately agnostic to the record type: it takes a
`detect_fn: Callable[[T], list]` closure rather than a `Detector` +
`TraceData` directly, so it does not need to know about `TraceData`/
`ScanMeta`/`project_id` plumbing (demo.py owns that wiring). That keeps this
gate reusable for any detector-shaped signal, not just tool mismatch.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Tuple, TypeVar

T = TypeVar("T")
TraceFixFn = Callable[[T], T]
DetectFn = Callable[[T], list]


@dataclass
class GateVerdict:
    name: str
    train_error_before: float
    train_error_after: float
    heldout_error_before: float
    heldout_error_after: float
    promoted: bool
    reason: str


def _error_rate(records: List[T], detect_fn: DetectFn) -> float:
    if not records:
        return 0.0
    n_with_issues = sum(1 for r in records if detect_fn(r))
    return n_with_issues / len(records)


def split_train_heldout(
    records: List[T], heldout_fraction: float = 0.4
) -> Tuple[List[T], List[T]]:
    """Deterministic split -- the last `heldout_fraction` of records (in the
    given order) become held-out. Deterministic rather than random so the
    toy's output is reproducible run to run; a real system would stratify
    or use a proper random split with a fixed seed.
    """
    n_heldout = max(1, round(len(records) * heldout_fraction))
    heldout = records[-n_heldout:]
    train = records[:-n_heldout]
    return train, heldout


def evaluate_fix_candidate(
    name: str,
    fix_fn: TraceFixFn,
    train: List[T],
    heldout: List[T],
    detect_fn: DetectFn,
) -> GateVerdict:
    """Apply fix_fn to both splits and decide promote/rollback using
    held-out error rate only (train error rate is reported for visibility,
    never used for the promotion decision)."""

    train_before = _error_rate(train, detect_fn)
    heldout_before = _error_rate(heldout, detect_fn)

    train_fixed = [fix_fn(t) for t in train]
    heldout_fixed = [fix_fn(t) for t in heldout]

    train_after = _error_rate(train_fixed, detect_fn)
    heldout_after = _error_rate(heldout_fixed, detect_fn)

    improved_on_heldout = heldout_after < heldout_before
    if improved_on_heldout:
        reason = (
            f"held-out error {heldout_before:.2f} -> {heldout_after:.2f} "
            f"(improved): PROMOTE"
        )
    else:
        reason = (
            f"held-out error {heldout_before:.2f} -> {heldout_after:.2f} "
            f"(no improvement; train alone showed {train_before:.2f} -> "
            f"{train_after:.2f}): ROLLBACK"
        )

    return GateVerdict(
        name=name,
        train_error_before=train_before,
        train_error_after=train_after,
        heldout_error_before=heldout_before,
        heldout_error_after=heldout_after,
        promoted=improved_on_heldout,
        reason=reason,
    )
