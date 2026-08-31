# counterfactual-eval-harness
An oversight layer for coding agents: replay a failed run under a governance policy, measure the compute/cost it saves, and catch false stops before they ship.

# Counterfactual Evaluation Harness for Coding Agents

An oversight/evaluation layer for generative coding agents. Given a failed
agent run, it rolls the target repo back to the moment before the failure,
replays two parallel paths from that checkpoint (unsupervised vs.
governed), and reports whether the stopping policy would have saved
compute/cost -- and whether it would have wrongly stopped a run that
actually worked.

## Folder structure
counterfactual-harness/
├── .gitignore
├── README.md
├── requirements.txt
├── src/
│   ├── __init__.py
│   ├── core/
│   │   ├── __init__.py
│   │   └── models.py
│   ├── checkpoint/
│   │   ├── __init__.py
│   │   └── git_manager.py
│   ├── governance/
│   │   ├── __init__.py
│   │   └── stopping_policy.py
│   ├── simulation/
│   │   ├── __init__.py
│   │   ├── agent_stub.py
│   │   └── dual_path_harness.py
│   ├── reporting/
│   │   ├── __init__.py
│   │   └── roi_tracker.py
│   └── validation/
│       ├── __init__.py
│       └── false_stop_validator.py
├── examples/
│   ├── demo_checkpoint_and_roi.py
│   └── demo_live_repo.py
└── reports/
    ├── roi_report.json
    ├── roi_report.csv
    ├── roi_report_live.json
    └── roi_report_live.csv

## Architecture at a glance

1. **Checkpoint & Rollback** (`checkpoint/git_manager.py`) -- tags a
   restorable commit, or locates the last commit before a given
   timestamp, then hard-resets + cleans a repo (or a *forked copy* of it)
   back to that exact state. Every destructive op auto-tags a
   `safety/*` backup first.
2. **Dual-Path Simulation** (`simulation/dual_path_harness.py`) -- forks
   two independent working copies of the same checkpoint (via
   `git_manager.fork_working_copy`) so Path A and Path B can't
   contaminate each other, then drives a pluggable agent (scripted
   `DummyCodingAgent`, a real-repo `RealPatchAgent`, or a live LLM call)
   through each, gated by a `StoppingPolicy` (real for Path B,
   `NeverStopPolicy` for Path A).
3. **Compute & ROI Reporting** (`reporting/roi_tracker.py`) -- turns each
   path's `ToolCallRecord` history into latency + simulated token/dollar
   cost, then diffs Path A vs Path B into a savings report (JSON + CSV).
4. **False-Stop Validation** (`validation/false_stop_validator.py`) --
   runs the real test suite (`python -m pytest` by default, any shell
   command via `subprocess`) against Path B's frozen state after a
   governance stop. If tests pass anyway, it's flagged as a Type-I error.

## Library choices

| Concern | Library | Why |
|---|---|---|
| Git operations | `GitPython` | Typed, Pythonic wrapper over `git`; avoids hand-rolled subprocess parsing for reset/clean/tag/clone |
| Test execution | `subprocess` (stdlib) | Runner-agnostic -- works for pytest, npm test, make test, etc. |
| Token counting (simulated) | stdlib heuristic (`estimate_tokens`) | Zero dependencies for the dummy-agent phase |
| Token counting (real, future) | `tiktoken` or `litellm.token_counter` | Drop-in replacement for `estimate_tokens`; `litellm` also exposes live per-model `$/token` pricing via `litellm.model_cost` |
| Reporting | stdlib `json` / `csv` | No need for pandas at this scale; swap in later if reports grow multi-run |

## Quickstart

```bash
pip install -r requirements.txt
python examples/demo_checkpoint_and_roi.py   # synthetic scratch repo
python examples/demo_live_repo.py            # real cloned GitHub repo (benjaminp/six)
```

`demo_checkpoint_and_roi.py` spins up a scratch Git repo, creates a
checkpoint, forks it into a baseline and a governed path, runs the dummy
agent through both, runs the false-stop validator, and writes
`reports/roi_report.json` / `reports/roi_report.csv`.

`demo_live_repo.py` does the same thing against a real repo cloned live
from GitHub, with an agent that actually edits files and runs real
`pytest` each turn (no scripted booleans) -- including a deliberately
engineered Type-I error (a governance stop on code that had, in fact,
already passed) to demonstrate the false-stop validator catching it. See
`reports/roi_report_live.json` / `.csv`.

## Status

Modules 1 (checkpoint) and 3 (ROI reporting) are fully implemented per
the initial request. Modules 2 (dual-path harness) and 4 (false-stop
validator), plus the governance policy layer, are included as working
boilerplate -- functional enough to drive both demos end-to-end (including
against a real, live repository), but the detection heuristics in
`stopping_policy.py` and the agent trajectories in `agent_stub.py` are the
pieces to flesh out next (e.g. wiring in a real LLM call in place of
`RealPatchAgent`, richer loop-detection signals).
