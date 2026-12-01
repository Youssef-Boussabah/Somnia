"""Execute only the four checked-in public fixtures in fresh workspaces."""

from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from pydantic import ValidationError

from .checkpoint_worker import FIXTURES, read_if_present, snapshot
from .records import Attempt, EvaluationSlot, Observation, WorkerTrace
from .task import CUT_EXIT, INPUT


def execute_fixture(slot: EvaluationSlot) -> Observation:
    """Admit the planned fixture and intervention as a single execution identity."""
    fixture = slot.fixture
    cut_after_write = slot.scenario.cut_after_write
    if fixture not in FIXTURES:
        raise ValueError("unknown trusted fixture")
    if cut_after_write is not None and cut_after_write < 1:
        raise ValueError("write number must be positive")

    attempts: list[Attempt] = []
    output = None
    launches = 0

    def launch(workspace: Path, cut: int | None) -> Attempt:
        nonlocal launches
        launches += 1
        process = subprocess.run(
            [sys.executable, "-I", "-B", "-m", "somnia.dev_eval.checkpoint_worker", fixture, str(cut or 0)],
            cwd=workspace, capture_output=True, timeout=20, check=False,
        )
        try:
            trace = WorkerTrace.model_validate_json(process.stdout)
        except ValidationError:
            trace = None
        return Attempt(process.returncode, trace, snapshot(workspace))

    try:
        with TemporaryDirectory(prefix="somnia-b1-") as temporary:
            workspace = Path(temporary)
            (workspace / "input.json").write_bytes(INPUT)
            first = launch(workspace, cut_after_write)
            attempts.append(first)
            if cut_after_write is not None and first.return_code == CUT_EXIT:
                attempts.append(launch(workspace, None))
            output = read_if_present(workspace / "output.json")
    except (OSError, subprocess.TimeoutExpired) as exc:
        # Keep only the exception type, which has no machine-specific paths or environment values.
        return Observation(slot, tuple(attempts), output, type(exc).__name__, launches)
    return Observation(slot, tuple(attempts), output, launch_attempts=launches)
