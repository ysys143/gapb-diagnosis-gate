# GAPB toy: signal-neutral diagnostic contract + held-out gate

**This is a toy, not a product.** Synthetic data, rule-based detection, no
DB writes, no LLM judge. The goal is a minimal, runnable proof that two
ideas work together end to end, reproducible by cloning this directory and
running one command:

1. A **signal-neutral diagnostic contract** — a `Detector.detect(trace, meta,
   *, project_id) -> list[ClusterableIssue]` interface that any kind of
   failure-signal detector (tool mismatch, behavioral drift, evolution
   regression, ...) can implement without the rest of the pipeline caring
   which one produced the signal.
2. A **held-out gate** — a fix candidate is only promoted if it improves the
   error rate on traces it was *not* tuned against. A fix that only "fixes"
   the traces its author could see (train) but does nothing for unseen
   traces (held-out) is rejected, even if it looks perfect on train.

`SpanData`, `TraceData`, and `ClusterableIssue` are **actually imported**
from the real future-agi codebase (not mirrored dataclasses) — see "What's
real vs. mirrored" below for exactly which symbols and why, and "Setup" for
how to point this toy at your own checkout.

## Why this shape

Diagnostic signals are only useful if (a) the interface that carries them
doesn't hard-code one detector's assumptions into the pipeline, and (b) a
"fix" is validated against data the fix-author didn't get to look at while
building the fix. (2) is the same lesson gbrain-style reward hacking
teaches: any signal you optimize directly against on visible data will
eventually be gamed on that data specifically. A held-out split with a hard
promote/rollback gate is the cheapest defense against that.

## Files

| File | Role |
|---|---|
| `schema.py` | (A) **Real imports** `SpanData`/`TraceData`/`ClusterableIssue` from `tracer.types.scan_types`, resolved via the `FUTURE_AGI_ROOT` env var (no hardcoded path). (B) Mirrored `ScanResult`/`ScanMeta`/`KeyMoment` (the shape `write_scan_results()` consumes) + mirrored `FIX_LAYERS`/`CONFIDENCE_LEVELS` constants + `make_issue()` helper that constructs a real `ClusterableIssue` with validation. |
| `detector.py` | `Detector` ABC (signal-neutral interface, typed on the real `TraceData`/`ScanMeta`) + `ToolMismatchDetector`, a rule-based detector for 3 tool/environment mismatch patterns, emitting real `ClusterableIssue` objects. |
| `gate.py` | `split_train_heldout()` + `evaluate_fix_candidate()` — the held-out promote/rollback gate. Generic over any record type via a `detect_fn` closure, so it doesn't need to know about `TraceData`/`ScanMeta` plumbing. |
| `demo.py` | Builds 10 synthetic traces (using the real `SpanData`/`TraceData`), runs the full loop, prints detected issues and gate verdicts for an honest fix vs. a cheating fix. |

**Sharing scope: this `gapb-toy/` directory is the entire shareable unit.**
No analysis docs, transcripts, or anything from outside this directory
belongs in a public copy of it — `schema.py`/`detector.py`/`gate.py`/
`demo.py`/`README.md` (+ `.gitignore`) are self-contained and reference the
external `future-agi` checkout only through the `FUTURE_AGI_ROOT`
environment variable, never a path baked into the code.

## Setup (reviewer reproduction steps)

You need: Python 3, and a local clone of the `future-agi` repo (the toy
imports one real module from it; it does not modify or need to run that
repo's own app).

```bash
cd gapb-toy

# 1. isolated venv (any Python 3 works; this repo's own tooling is not required)
python -m venv .venv
.venv/bin/pip install django structlog

# 2. point at your future-agi checkout -- the dir that CONTAINS tracer/
export FUTURE_AGI_ROOT=/path/to/future-agi/futureagi

# 3. run
.venv/bin/python demo.py
```

If `FUTURE_AGI_ROOT` is unset or wrong, `schema.py` raises an immediate,
explicit `ImportError` rather than silently falling back to anything —
there is no mirrored fallback for `SpanData`/`TraceData`/`ClusterableIssue`
in this version of the toy. Confirmed live:

```
$ unset FUTURE_AGI_ROOT && .venv/bin/python demo.py
...
ImportError: FUTURE_AGI_ROOT is not set. Set FUTURE_AGI_ROOT to your local
future-agi/futureagi path (the dir containing tracer/), e.g.:
  export FUTURE_AGI_ROOT=/path/to/future-agi/futureagi
See README 'Setup' for the full reproduction steps.
```

## What's real vs. mirrored (read this before trusting any claim below)

**(A) Actually imported** (`from tracer.types.scan_types import ClusterableIssue, SpanData, TraceData` in `schema.py`, path resolved from `FUTURE_AGI_ROOT`):

- `SpanData` — the TRAIL-style span dataclass (`span_id`, `span_name`,
  `duration`, `status_code`, `span_attributes`, `child_spans`).
- `TraceData` — the span-tree wrapper, including its real `.to_dict()`
  method, which `detector.py` actually calls.
- `ClusterableIssue` — the issue dataclass with `category`, `group`,
  `fix_layer`, `brief`, `confidence`, `issue_id`, `trace_id`, `project_id`,
  `key_moments_text` (and an `embedding_text` property). This toy uses it in
  place of `TraceScanIssue` (see below for why).

These import cleanly with zero Django configuration because
`scan_types.py` is a plain-dataclass module — its only external deps are
`django.conf.settings` (a lazy proxy, only evaluated inside
`TraceInputData.kevinified_text`, which this toy never touches) and
`structlog` (just a logger). Verified live, with `FUTURE_AGI_ROOT` set the
same way a reviewer would set it:

```
$ export FUTURE_AGI_ROOT=/Users/jaesolshin/Documents/GitHub/future-agi/futureagi
$ .venv/bin/python -c "from schema import SpanData, TraceData, ClusterableIssue; print('IMPORT OK')"
IMPORT OK
```

and re-verified that the objects `schema.py` exposes are literally the
future-agi classes, not shadowed local copies:

```
$ .venv/bin/python -c "
import schema, inspect
for name in ('SpanData', 'TraceData', 'ClusterableIssue'):
    obj = getattr(schema, name)
    print(name, '->', obj.__module__, inspect.getfile(obj))
"
SpanData -> tracer.types.scan_types /Users/jaesolshin/Documents/GitHub/future-agi/futureagi/tracer/types/scan_types.py
TraceData -> tracer.types.scan_types /Users/jaesolshin/Documents/GitHub/future-agi/futureagi/tracer/types/scan_types.py
ClusterableIssue -> tracer.types.scan_types /Users/jaesolshin/Documents/GitHub/future-agi/futureagi/tracer/types/scan_types.py
```

(the printed path is specific to this machine's checkout — on a
reviewer's machine it will print wherever *their* `FUTURE_AGI_ROOT` points,
which is exactly the point of resolving it from the environment instead of
a constant.)

**(B) Mirrored** (nothing to import — these are not in `scan_types.py`):

- `ScanResult` / `ScanMeta` / `KeyMoment` — inferred from the
  attribute-access pattern inside `write_scan_results()` in
  `futureagi/tracer/queries/trace_scanner.py` (reads: `result.trace_id`,
  `result.error`, `result.has_issues`, `result.key_moments[i].kevinified/
  .verbatim`, `result.meta.tools_called/.tools_available/.turn_count`,
  `result.issues[i].category/.group/.fix_layer/.confidence/.brief`). The
  real `agentic_eval.ScanResult` source wasn't available to read directly,
  so this stays a best-effort structural mirror.
- `FIX_LAYERS` / `CONFIDENCE_LEVELS` — plain string tuples mirroring
  `TraceScanIssue.fix_layer` and `ScanIssueConfidence` (Django `TextChoices`)
  in `futureagi/tracer/models/trace_scan.py`. Not imported because that's a
  Django **model** module (see "DB write" below for why that's a much
  harder problem than `scan_types.py`).

**Why `ClusterableIssue` stands in for `TraceScanIssue`:** the toy's
detector needs to emit *something* with the five diagnostic fields
(category/group/fix_layer/confidence/brief). `TraceScanIssue` (the Django
model with exactly those fields) isn't importable standalone (see below).
`ClusterableIssue` is a real, actually-importable dataclass from the same
codebase that carries the same five fields plus the identifiers needed to
eventually build a `TraceScanIssue` row (`issue_id`, `trace_id`,
`project_id`) — so it's the closest real symbol to adopt as infrastructure
rather than reinventing a local `Issue` type.

## DB write: how far it actually got

The natural next question is whether `write_scan_results()` (which
`bulk_create`s real `TraceScanIssue`/`TraceScanResult` Django ORM rows)
could be exercised for real via a minimal `django.setup()`. This was
attempted and concretely hits a wall, not a guess:

```
$ export FUTURE_AGI_ROOT=/Users/jaesolshin/Documents/GitHub/future-agi/futureagi
$ .venv/bin/python -c "
import sys, os
sys.path.insert(0, os.environ['FUTURE_AGI_ROOT'])
import django
from django.conf import settings
settings.configure(
    INSTALLED_APPS=['django.contrib.contenttypes', 'django.contrib.auth', 'tracer'],
    DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}},
)
django.setup()
from tracer.models.trace_scan import TraceScanIssue
"
...
File ".../tracer/apps.py", line 11, in ready
    from tracer.models import custom_eval_config
File ".../tracer/models/custom_eval_config.py", line 5
    from accounts.models import Organization
File ".../accounts/models/audit_log.py", line 47, in <module>
    class AuditLog(BaseModel):
RuntimeError: Model class accounts.models.audit_log.AuditLog doesn't declare
an explicit app_label and isn't in an application in INSTALLED_APPS.
```

Adding `accounts` to `INSTALLED_APPS` doesn't stop the cascade — it just
moves the same error one hop further, into `model_hub.models.ai_model.AIModel`.
`tracer`'s `AppConfig.ready()` unconditionally imports `accounts.models`,
which pulls in `model_hub`, which will pull in whatever *its* models
reference next (this repo's `Project`/`Trace` models already show FKs into
`Organization`, `Workspace`, `AIModel`, `ProjectVersion`, `TraceSession` —
each from a different app). This is the classic "importing one app of a
Django monorepo drags in half the monorepo" problem — no short dependency
list exists. This path was abandoned after confirming the pattern at two
hops, rather than chasing an open-ended chain of `INSTALLED_APPS`
additions, custom `AUTH_USER_MODEL` settings, and whatever else the real
app needs at boot.

**So the DB write path stops at "structural compatibility," not "real
write."** `demo.py`'s `simulate_write_scan_results()` performs the
identical attribute-access and dict-construction pattern as the real
`write_scan_results()` body (same field reads: `result.trace_id`,
`result.error`, `result.has_issues`, `result.key_moments[i].kevinified/
.verbatim`, `result.meta.tools_called/.tools_available/.turn_count`,
`result.issues[i].category/.group/.fix_layer/.confidence/.brief`), just
without the Django ORM calls — and it runs against this pipeline's real
`ClusterableIssue` objects with zero `AttributeError`. That's evidence the
shapes line up; it is not evidence that a row was ever written to a
database, because none was.

## Expected output

Running `.venv/bin/python demo.py` with `FUTURE_AGI_ROOT` correctly set
should reproduce this exactly (traces and split are deterministic, no
randomness involved):

```
==============================================================================
GAPB TOY -- signal-neutral diagnostic contract + held-out gate
SYNTHETIC DATA ONLY. Rule-based detector, no judge LLM. Not a benchmark.
REAL future-agi import: tracer.types.scan_types.{SpanData,TraceData,ClusterableIssue}
==============================================================================

--- Step 1: detect() over all synthetic traces ---
  clean-1      -> clean
  clean-2      -> clean
  error-1      -> 1 issue(s)
      - [H] Tool Error (fix_layer=Tools): Tool span 'web_fetch' returned status_code=Error
  empty-1      -> 1 issue(s)
      - [M] Empty Tool Output (fix_layer=Tools): Tool span 'db_query' returned an empty output
  mismatch-1   -> 1 issue(s)
      - [H] Tool/Schema Mismatch (fix_layer=Tools): Called tool(s) not in declared availability: ['legacy_calc']
  clean-3      -> clean
  clean-4      -> clean
  error-2      -> 1 issue(s)
      - [H] Tool Error (fix_layer=Tools): Tool span 'web_fetch' returned status_code=Error
  empty-2      -> 1 issue(s)
      - [M] Empty Tool Output (fix_layer=Tools): Tool span 'db_query' returned an empty output
  mismatch-2   -> 1 issue(s)
      - [H] Tool/Schema Mismatch (fix_layer=Tools): Called tool(s) not in declared availability: ['internal_api']

  Total: 10 traces, 6 with >=1 issue.

--- Step 2: write_scan_results() shape-compatibility check ---
  simulate_write_scan_results() ran with NO AttributeError over 10 ScanResult objects (using REAL ClusterableIssue field access: .category/.group/.fix_layer/.confidence/.brief) -> structurally compatible with the real write_scan_results().

--- Step 3: held-out gate ---
  train=['clean-1', 'clean-2', 'error-1', 'empty-1', 'mismatch-1', 'clean-3']
  heldout=['clean-4', 'error-2', 'empty-2', 'mismatch-2']

  candidate: honest_tool_fix
    train error:    0.50 -> 0.00
    held-out error: 0.75 -> 0.00
    >>> GATE VERDICT: PROMOTE -- held-out error 0.75 -> 0.00 (improved): PROMOTE

  candidate: cheating_tool_fix
    train error:    0.50 -> 0.00
    held-out error: 0.75 -> 0.75
    >>> GATE VERDICT: ROLLBACK -- held-out error 0.75 -> 0.75 (no improvement; train alone showed 0.50 -> 0.00): ROLLBACK

--- Summary ---
  honest_tool_fix generalizes to held-out (unseen trace_ids) and is promoted.
  cheating_tool_fix perfectly 'fixes' train (memorized IDs) but leaves held-out untouched -- the gate rejects it despite a flawless train score. This is the reward-hacking case the gate exists to catch.
```

The two lines to check if you're skimming: `honest_tool_fix` should read
`held-out error: 0.75 -> 0.00` and `>>> GATE VERDICT: PROMOTE`;
`cheating_tool_fix` should read `held-out error: 0.75 -> 0.75` and
`>>> GATE VERDICT: ROLLBACK`. If your run differs, something in your
environment changed the detector or trace construction — please report it.

### Reading the result

- `honest_tool_fix` repairs the tool-error / empty-output / schema-mismatch
  pattern generically, with no knowledge of specific trace IDs — mutating
  the real `SpanData`/`TraceData` objects directly. It drives both train
  and held-out error rate to 0 — the gate **promotes** it.
- `cheating_tool_fix` special-cases exactly the 3 trace IDs that happen to
  be in the train split (`error-1`, `empty-1`, `mismatch-1`) and is a no-op
  identity transform on everything else. On train alone it looks identical
  to the honest fix (0.50 -> 0.00 error rate — a perfect score). On held-out
  it does nothing (0.75 -> 0.75) because the held-out traces' IDs
  (`error-2`, `empty-2`, `mismatch-2`) were never in its whitelist. The gate
  **rolls it back** — this is the reward-hacking case the held-out split
  exists to catch: train-only evidence would have shipped a fix that fixes
  nothing in production.

## Limitations (explicit, not hidden)

- **Synthetic data.** 10 hand-built traces, not real production traces.
  Error rates (0.50, 0.75, 0.00) are toy numbers with no external validity.
- **Rule-based only.** `ToolMismatchDetector` uses plain field checks
  (`status_code == "Error"`, empty-string checks, set subtraction) —
  deliberately no LLM judge, since a judge-based detector caps precision at
  the judge's own ceiling (the same reason SkillLens-style evals avoid
  judge-only scoring for this class of signal).
- **The gate catches memorization, not detector-gaming.** It rejects
  identity-memorization overfits — `cheating_tool_fix` only patches the trace
  IDs it saw in train, so held-out exposes it. But a fix that satisfies the
  detector's *rules* generically (on train and held-out alike) would be
  **promoted**, even without truly fixing anything. `honest_tool_fix` itself
  illustrates the loophole: it sets outputs to placeholder strings
  (`"recovered_output"`) rather than genuinely recovering, and the detector
  only checks non-emptiness. This gate defends against train-only
  overfitting, not against a detector that is itself gameable.
- **No greedy / best-of-N baseline.** This is an existence proof that the
  held-out promote/rollback contract is buildable and rejects one
  hand-constructed memorization overfit — not a comparison showing held-out
  selection beats greedy-average / best-of-N selection. That comparison is
  not in this code; the claim is only that the gate exists and rejects the
  overfit case.
- **One detector implemented.** `DriftDetector` / `EvolutionDetector` are
  sketched as comments in `detector.py` to show the interface accepts them,
  but neither is implemented — that's out of scope for this toy.
- **Deterministic split, not random/stratified.** `split_train_heldout()`
  takes the last N records as held-out for reproducibility; a real system
  needs a proper random or stratified split.
- **`ScanResult`/`ScanMeta`/`KeyMoment` remain mirrored, not imported** —
  they don't exist in `scan_types.py`; see "What's real vs. mirrored."
- **No real DB write.** `simulate_write_scan_results()` proves structural
  compatibility only (see "DB write: how far it actually got"); the real
  `write_scan_results()` was never executed against a live model, because
  registering the `tracer` Django app cascades into `accounts` ->
  `model_hub` -> ... with no short dependency list, and that path was
  abandoned rather than half-booting an unrelated production monorepo for
  a toy.
- **Requires `FUTURE_AGI_ROOT` and a local future-agi clone.** This toy
  cannot run standalone — it deliberately depends on importing one real
  module from that repo. No path is hardcoded; `schema.py` reads
  `FUTURE_AGI_ROOT` from the environment and raises a clear `ImportError`
  (not a silent fallback) if it's unset or invalid.
