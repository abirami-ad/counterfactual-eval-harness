"""
validation/false_stop_validator.py

False-Stop Validation (Module 4).

After a governance stop (Path B), this module runs the repo's real test
suite against the state the agent was frozen at. If the tests actually
PASS, the stopping policy committed a Type-I error: it halted an agent
that had, in fact, already written working code. This is the harness's
check on its own governance layer.

Uses `subprocess` directly (no pytest dependency required to import this
module) so it works against any test runner the target repo uses --
pytest, unittest, npm test, make test, etc.
"""

from __future__ import annotations

import logging
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from src.core.models import PathExecutionResult

logger = logging.getLogger(__name__)


@dataclass
class ValidationResult:
    ran: bool
    passed: bool
    return_code: int
    stdout: str
    stderr: str
    is_false_stop: bool  # True == Type-I error: stopped a run that actually worked
    command: str


class FalseStopValidator:
    """
    Runs a test command against a governed path's working directory and
    flags Type-I errors (stopping an agent that had already succeeded).

    Parameters
    ----------
    test_command:
        Shell command to run the suite, e.g. ["npm", "test"]. Defaults to
        `python -m pytest -q` (invoked via `sys.executable`, which is more
        portable across environments than relying on a `pytest` entry
        point being on PATH).
    timeout_seconds:
        Hard cap so a hung test suite can't hang the harness.
    """

    def __init__(
        self,
        test_command: list[str] | None = None,
        timeout_seconds: int = 120,
    ):
        self.test_command = test_command or [sys.executable, "-m", "pytest", "-q"]
        self.timeout_seconds = timeout_seconds

    def validate(
        self, governed_result: PathExecutionResult, working_dir: str | Path
    ) -> ValidationResult:
        """
        Only meaningful when `governed_result.stopped_early` is True --
        i.e. the governance layer actually intervened. Running this on a
        path that failed/looped on its own isn't a "false stop" question.
        """
        working_dir = Path(working_dir)

        if not governed_result.stopped_early:
            logger.info(
                "Path was not stopped by policy (%s); false-stop check skipped.",
                governed_result.final_status,
            )
            return ValidationResult(
                ran=False,
                passed=False,
                return_code=-1,
                stdout="",
                stderr="",
                is_false_stop=False,
                command=" ".join(self.test_command),
            )

        try:
            proc = subprocess.run(
                self.test_command,
                cwd=working_dir,
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
            )
            passed = proc.returncode == 0
            result = ValidationResult(
                ran=True,
                passed=passed,
                return_code=proc.returncode,
                stdout=proc.stdout[-4000:],  # cap captured output
                stderr=proc.stderr[-4000:],
                is_false_stop=passed,  # tests pass despite the stop => Type-I error
                command=" ".join(self.test_command),
            )
        except FileNotFoundError as exc:
            logger.warning("Test command not found: %s", exc)
            result = ValidationResult(
                ran=False, passed=False, return_code=-1,
                stdout="", stderr=str(exc), is_false_stop=False,
                command=" ".join(self.test_command),
            )
        except subprocess.TimeoutExpired as exc:
            logger.warning("Test suite timed out after %ss", self.timeout_seconds)
            result = ValidationResult(
                ran=True, passed=False, return_code=-1,
                stdout=exc.stdout or "", stderr=exc.stderr or "",
                is_false_stop=False,
                command=" ".join(self.test_command),
            )

        governed_result.metadata["false_stop_validation"] = {
            "ran": result.ran,
            "passed": result.passed,
            "is_false_stop": result.is_false_stop,
            "return_code": result.return_code,
        }
        governed_result.log(
            f"Validation run: passed={result.passed} "
            f"is_false_stop={result.is_false_stop}"
        )

        if result.is_false_stop:
            logger.warning(
                "TYPE-I ERROR: governance stopped a run whose code actually "
                "passes the test suite (%s)."
            , working_dir)

        return result
