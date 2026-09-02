"""
examples/demo_checkpoint_and_roi.py

End-to-end smoke test of the harness using a disposable scratch repo:

1. Create a throwaway Git repo with one failing test.
2. Checkpoint it (Module 1).
3. Fork it into Path A (baseline, never stops) and Path B (governed, loop
   detection active) and run the dummy agent through both (Module 2).
4. Run the false-stop validator against Path B's frozen state (Module 4).
5. Compute and export the ROI/savings report (Module 3).

Run with:  python examples/demo_checkpoint_and_roi.py
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# Make `src` importable regardless of current working directory.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from git import Repo  # noqa: E402

from src.checkpoint.git_manager import GitCheckpointManager  # noqa: E402
from src.governance.stopping_policy import LoopDetectionPolicy  # noqa: E402
from src.reporting.roi_tracker import ROITracker  # noqa: E402
from src.simulation.dual_path_harness import DualPathHarness  # noqa: E402
from src.validation.false_stop_validator import FalseStopValidator  # noqa: E402


def build_scratch_repo(root: Path) -> Path:
    """Create a minimal repo with one intentionally-failing test."""
    repo_dir = root / "scratch_target_repo"
    repo_dir.mkdir(parents=True, exist_ok=True)

    (repo_dir / "app.py").write_text(
        "def add(a, b):\n"
        "    return a - b  # bug: should be a + b\n"
    )
    (repo_dir / "test_app.py").write_text(
        "from app import add\n\n"
        "def test_add():\n"
        "    assert add(2, 2) == 4\n"
    )

    repo = Repo.init(repo_dir)
    repo.git.add(A=True)
    repo.index.commit("initial commit: buggy add()")
    return repo_dir


def main() -> None:
    tmp_root = Path(tempfile.mkdtemp(prefix="cf-harness-demo-"))
    print(f"Scratch workspace: {tmp_root}")

    try:
        repo_dir = build_scratch_repo(tmp_root)

        # ---- Module 1: checkpoint the "pre-failure" state ----
        git_manager = GitCheckpointManager(repo_dir)
        checkpoint = git_manager.create_checkpoint("pre-agent-run snapshot")
        print(f"Checkpoint created: {checkpoint.tag} @ {checkpoint.short_hash()}")

        # ---- Module 2: dual-path simulation ----
        harness = DualPathHarness(
            git_manager=git_manager,
            checkpoint=checkpoint,
            work_root=tmp_root / "paths",
            max_turns=6,
            failure_mode="infinite_loop",  # try "eventually_succeeds" to see a false stop
        )
        policy = LoopDetectionPolicy(window=3, max_repeats=3)
        baseline_result, governed_result = harness.run_both(policy)

        print("\n--- Path A (baseline) log ---")
        print("\n".join(baseline_result.terminal_log))
        print("\n--- Path B (governed) log ---")
        print("\n".join(governed_result.terminal_log))

        # ---- Module 4: false-stop validation ----
        validator = FalseStopValidator(test_command=[sys.executable, "-m", "pytest", "-q"])
        validation = validator.validate(governed_result, harness.governed_dir)
        print(f"\nFalse-stop validation: ran={validation.ran} "
              f"passed={validation.passed} is_false_stop={validation.is_false_stop}")

        # ---- Module 3: ROI / savings report ----
        tracker = ROITracker()
        reports_dir = PROJECT_ROOT / "reports"
        json_path = tracker.to_json(baseline_result, governed_result, reports_dir / "roi_report.json")
        csv_path = tracker.to_csv(baseline_result, governed_result, reports_dir / "roi_report.csv")

        savings = tracker.compute_savings(baseline_result, governed_result)["savings"]
        print("\n--- ROI summary ---")
        for k, v in savings.items():
            print(f"{k}: {v}")

        print(f"\nJSON report: {json_path}")
        print(f"CSV report:  {csv_path}")

    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    main()
