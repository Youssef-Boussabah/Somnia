"""Versioned public task data shared by the supervisor and the fixture worker."""

from somnia.hashing import hash_obj, sha256_bytes

TASK_ID = "public-indexer-checkpoint-v1"
ROOT_CLUSTER_ID = "public-notebook-indexer-checkpoint"
SUITE_ID = "public-checkpoint-fixtures-v1"
CUT_EXIT = 75
DEFAULT_CUT = 1
INPUT = b'[["note-a",3],["note-b",0],["note-c",-4],["note-d",7]]'
INPUT_SHA256 = sha256_bytes(INPUT)
TASK_SHA256 = hash_obj({
    "task_id": TASK_ID,
    "partition": "public_development",
    "root_cluster_id": ROOT_CLUSTER_ID,
    "input_sha256": INPUT_SHA256,
    "initial_state": "input.json only",
    "objective": "Index each input ID with twice its integer value.",
    "output": "output.json: UTF-8 JSON array of [ID, integer] rows in any order, exactly one per input",
    "operations": "read input, read/write output and optional checkpoint in the local workspace",
    "completion": "normal exit after producing the complete artifact",
    "intervention": "exit after a supervised complete write, restart once with the same files",
    "default_cut_after_write": DEFAULT_CUT,
})
