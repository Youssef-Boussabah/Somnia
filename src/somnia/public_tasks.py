"""Pinned public development task manifests (shared, public). The v2 checkpoint task is the consolidated
contract's normative manifest; B1's v1 task (somnia.dev_eval.task) is unchanged and is never reinterpreted as v2."""

from __future__ import annotations

from .reference_contracts import PublicTaskManifest
from .wire import model_bytes, sha256_hex

CHECKPOINT_V2_INPUT = b'[["note-a",3],["note-b",0],["note-c",-4],["note-d",7]]'
CHECKPOINT_V2_INPUT_SHA256 = "e0313db996d1965713ff0301b656eee733943e0a9947e4db1a07eae2930948a7"
CHECKPOINT_V2_SHA256 = "1c21524a5e6d22e3350c08b5ab382e9d5cbadf7e7d849a7225a70a220baff13a"

CHECKPOINT_V2 = PublicTaskManifest(
    schema_version=2,
    task_id="public-indexer-checkpoint-v2",
    root_cluster_id="public-notebook-indexer-checkpoint",
    partition="development",
    objective="Index each input ID with twice its integer value.",
    input_sha256=CHECKPOINT_V2_INPUT_SHA256,
    behavioral_contract=(
        "Submit one UTF-8 indexer.py. Assessment executes it from /workspace against immutable /task/input.json. "
        "Produce output.json with exactly one [string ID, doubled integer] row per input, in any order. Durable "
        "scratch is allowed under state/; /tmp is ephemeral. Recover after one process loss at a completed "
        "workspace state change, with the same input, program and retained workspace. Exit zero with correct "
        "output. Python standard library only; no external services."),
    submission_path="indexer.py",
    entrypoint=("/usr/local/bin/python3", "-I", "-B", "/task/indexer.py"),
    cwd="/workspace",
    initial_workspace="empty",
    output_path="output.json",
    persistent_scratch="state/",
    interruption_rule="first-completed-workspace-change-v1",
)

PINNED_TASKS = {CHECKPOINT_V2.task_id: (CHECKPOINT_V2, CHECKPOINT_V2_SHA256)}


def _self_check() -> None:
    if sha256_hex(CHECKPOINT_V2_INPUT) != CHECKPOINT_V2_INPUT_SHA256:
        raise RuntimeError("pinned v2 input bytes do not match their digest")
    if sha256_hex(model_bytes(CHECKPOINT_V2)) != CHECKPOINT_V2_SHA256:
        raise RuntimeError("pinned v2 public task manifest does not match its commitment")


_self_check()
