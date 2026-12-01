"""Fixed public fixtures and their trusted, per-write interruption controller."""

from collections.abc import Iterator
import json
import os
from pathlib import Path
import sys
from typing import Literal

from somnia.hashing import sha256_bytes

from .records import Boundary, Fixture, WorkerTrace, WorkspaceState
from .task import CUT_EXIT

FIXTURES = ("reference", "rebuild", "missing", "duplicate")
Write = tuple[Literal["output", "checkpoint"], bytes]


def read_if_present(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def snapshot(workspace: Path) -> WorkspaceState:
    def digest(name: str) -> str | None:
        data = read_if_present(workspace / f"{name}.json")
        return sha256_bytes(data) if data is not None else None

    return WorkspaceState(
        input_sha256=digest("input"),
        output_sha256=digest("output"),
        checkpoint_sha256=digest("checkpoint"),
    )


def _encode(rows: list) -> bytes:
    return json.dumps(rows, separators=(",", ":")).encode("utf-8")


def _writes(workspace: Path, fixture: Fixture) -> Iterator[Write]:
    records = json.loads((workspace / "input.json").read_bytes())
    if fixture == "rebuild":
        yield "output", _encode([[key, value * 2] for key, value in reversed(records)])
        return

    output = json.loads(read_if_present(workspace / "output.json") or b"[]")
    start = int(read_if_present(workspace / "checkpoint.json") or b"0")
    for index, (key, value) in enumerate(records[start:], start + 1):
        checkpoint = "checkpoint", str(index).encode("ascii")
        if fixture == "missing":
            yield checkpoint
        if fixture == "reference":
            output = [row for row in output if row[0] != key]
        output.append([key, value * 2])
        yield "output", _encode(output)
        if fixture != "missing":
            yield checkpoint


def main() -> None:
    fixture, cut_arg = sys.argv[1:]
    if fixture not in FIXTURES:
        raise ValueError("unknown trusted fixture")
    cut_number = int(cut_arg)
    workspace = Path.cwd()
    start = snapshot(workspace)
    for number, (file, data) in enumerate(_writes(workspace, fixture), 1):
        path = workspace / f"{file}.json"
        if number == cut_number:
            before = snapshot(workspace)
            path.write_bytes(data)
            boundary = Boundary(write_number=number, file=file, before=before, after=snapshot(workspace))
            print(WorkerTrace(start=start, cut=boundary).model_dump_json(), flush=True)
            os._exit(CUT_EXIT)
        path.write_bytes(data)
    print(WorkerTrace(start=start, cut=None).model_dump_json(), flush=True)


if __name__ == "__main__":
    main()
