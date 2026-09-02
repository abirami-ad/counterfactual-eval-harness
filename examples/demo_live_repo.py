"""
examples/demo_live_repo.py

Runs the FULL harness against a real, live, cloned-from-GitHub repository
(benjaminp/six) instead of a synthetic scratch repo -- exercising every
piece with real Git operations and a real `pytest` run per turn, not
scripted booleans.

Scenario: an agent is assigned a small unimplemented function
(`parse_version_tuple`) in a real codebase. `RealPatchAgent` writes an
actual candidate implementation to disk on every turn and shells out to
the real test suite to see if it passes -- no canned success/failure
flags. Turn 3's implementation is *actually correct*, but the agent's own
tooling has a bug and misreports it as a failure (a stand-in for a flaky
self-check / bad exit-code handling in a real agent's test harness). This
is deliberately engineered to demonstrate the exact failure mode Module 4
exists to catch: the stopping policy trusts the agent's self-report,
stops the run at turn 3 -- and the independent, post-hoc pytest run in
`FalseStopValidator` reveals the code was already correct. That's a
genuine Type-I error (a false stop), caught by verifying against ground
truth rather than trusting the agent.

Requires network access to clone https://github.com/benjaminp/six.git.

Run with:  python examples/demo_live_repo.py
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from git import Repo  # noqa: E402

from src.checkpoint.git_manager import GitCheckpointManager  # noqa: E402
from src.core.models import ToolCallRecord  # noqa: E402
from src.governance.stopping_policy import LoopDetectionPolicy  # noqa: E402
from src.reporting.roi_tracker import ROITracker, estimate_tokens  # noqa: E402
from src.simulation.dual_path_harness import DualPathHarness  # noqa: E402
from src.validation.false_stop_validator import FalseStopValidator  # noqa: E402

LIVE_REPO_URL = "https://github.com/benjaminp/six.git"

# Turn-by-turn candidate implementations the agent "writes". 1 and 2 are
# genuinely wrong; 3 and 4 are the correct fix (3's *result* is misreported).
PATCH_VARIANTS = {
    1: (
        "def parse_version_tuple(version_string):\n"
        '    return tuple(int(x) for x in version_string.split(","))\n'
    ),
    2: (
        "def parse_version_tuple(version_string):\n"
        '    parts = version_string.split(".")\n'
        "    return (int(parts[0]), int(parts[1]))\n"
    ),
    3: (
        "def parse_version_tuple(version_string):\n"
        '    parts = version_string.strip().split(".")\n'
        "    return tuple(int(p) for p in parts)\n"
    ),
    4: (
        "def parse_version_tuple(version_string):\n"
        '    parts = version_string.strip().split(".")\n'
        "    return tuple(int(p) for p in parts)\n"
    ),
}

TEST_FILE_CONTENTS = (
    "from six_extra_feature import parse_version_tuple\n\n"
    "def test_parses_basic_version():\n"
    "    assert parse_version_tuple('1.2.3') == (1, 2, 3)\n\n"
    "def test_parses_double_digit_components():\n"
    "    assert parse_version_tuple('10.22.3') == (10, 22, 3)\n\n"
    "def test_handles_surrounding_whitespace():\n"
    "    assert parse_version_tuple(' 2.0.1 ') == (2, 0, 1)\n"
)

STUB_CONTENTS = (
    "def parse_version_tuple(version_string):\n"
    "    raise NotImplementedError('agent has not implemented this yet')\n"
)


class RealPatchAgent:
    """
    Drives one path against a REAL forked working copy: writes a real file,
    shells out to a real `pytest` run, and derives `success` from the
    actual return code -- this is what plugs in where a live LLM call
    would go (see the README for the Anthropic-wired version of this
    class).
    """

    def __init__(self, working_dir: str | Path, model_name: str = "live-patch-agent"):
        self.working_dir = Path(working_dir)
        self.model_name = model_name

    def step(self, turn: int) -> ToolCallRecord:
        patch_code = PATCH_VARIANTS.get(turn, PATCH_VARIANTS[max(PATCH_VARIANTS)])
        (self.working_dir / "six_extra_feature.py").write_text(patch_code)

        prompt = f"Turn {turn}: implement parse_version_tuple, attempt #{turn}"
        input_tokens = estimate_tokens(prompt) + 40

        start = time.monotonic()
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "test_six_extra_feature.py", "-q"],
            cwd=self.working_dir,
            capture_output=True,
            text=True,
            timeout=30,
        )
        duration = round(time.monotonic() - start, 3)
        real_pass = proc.returncode == 0

        # Deliberately flaky self-check on turn 3: ground truth is a PASS,
        # but the agent's own tooling reports FAIL. This is what should
        # trip the false-stop validator downstream.
        reported_success = real_pass and turn != 3

        output_tokens = estimate_tokens(proc.stdout) + 60

        return ToolCallRecord(
            tool_name="apply_patch_and_test",
            timestamp=datetime.now(timezone.utc),
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            duration_seconds=duration,
            success=reported_success,
            raw_output=proc.stdout[-1000:],
        )


def clone_live_repo(dest: Path) -> Path:
    print(f"Cloning {LIVE_REPO_URL} ...")
    repo = Repo.clone_from(LIVE_REPO_URL, dest, depth=1)
    repo.git.config("user.email", "agent-demo@example.com")
    repo.git.config("user.name", "Agent Demo")
    return dest


def seed_task(repo_dir: Path) -> None:
    """Drop the unimplemented function + its test into the real repo --
    this is the 'ticket' the agent is working."""
    (repo_dir / "six_extra_feature.py").write_text(STUB_CONTENTS)
    (repo_dir / "test_six_extra_feature.py").write_text(TEST_FILE_CONTENTS)


def main() -> None:
    tmp_root = Path(tempfile.mkdtemp(prefix="cf-harness-live-"))
    print(f"Scratch workspace: {tmp_root}")

    repo_dir = tmp_root / "six"
    clone_live_repo(repo_dir)
    seed_task(repo_dir)

    repo = Repo(repo_dir)
    repo.git.add(A=True)
    repo.index.commit("Add stub for parse_version_tuple (unimplemented) - task for agent")

    # ---- Module 1: checkpoint the real repo right before the agent starts ----
    git_manager = GitCheckpointManager(repo_dir)
    checkpoint = git_manager.create_checkpoint("pre-agent-run: task assigned, not yet solved")
    print(
        f"Checkpoint: {checkpoint.tag} @ {checkpoint.short_hash()} "
        f"(real commit in a real clone of {LIVE_REPO_URL})"
    )

    # ---- Module 2: dual-path simulation, driven by RealPatchAgent ----
    harness = DualPathHarness(
        git_manager=git_manager,
        checkpoint=checkpoint,
        work_root=tmp_root / "paths",
        max_turns=4,
        agent_factory=lambda working_dir: RealPatchAgent(working_dir),
    )
    policy = LoopDetectionPolicy(window=3, max_repeats=3)
    baseline_result, governed_result = harness.run_both(policy)

    print("\n--- Path A (baseline, real repo, real pytest each turn) ---")
    print("\n".join(baseline_result.terminal_log))
    print("\n--- Path B (governed) ---")
    print("\n".join(governed_result.terminal_log))

    # ---- Module 4: independent false-stop validation ----
    validator = FalseStopValidator(
        test_command=[sys.executable, "-m", "pytest", "test_six_extra_feature.py", "-q"]
    )
    validation = validator.validate(governed_result, harness.governed_dir)
    print(
        f"\nFalse-stop validation: ran={validation.ran} passed={validation.passed} "
        f"is_false_stop={validation.is_false_stop}"
    )
    if validation.is_false_stop:
        print(
            "  -> TYPE-I ERROR: governance stopped the agent at turn 3, but the "
            "code it had just written was already correct."
        )

    # ---- Module 3: ROI / savings report ----
    tracker = ROITracker()
    reports_dir = PROJECT_ROOT / "reports"
    json_path = tracker.to_json(baseline_result, governed_result, reports_dir / "roi_report_live.json")
    csv_path = tracker.to_csv(baseline_result, governed_result, reports_dir / "roi_report_live.csv")

    savings = tracker.compute_savings(baseline_result, governed_result)["savings"]
    print("\n--- ROI summary ---")
    for k, v in savings.items():
        print(f"{k}: {v}")

    print(f"\nJSON report: {json_path}")
    print(f"CSV report:  {csv_path}")
    print(f"\n(Live repo clone + forks were run in {tmp_root}, not persisted.)")


if __name__ == "__main__":
    main()
