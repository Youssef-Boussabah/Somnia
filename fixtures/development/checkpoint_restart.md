# Public task: checkpoint and restart a notebook index

**Task ID** `public-indexer-checkpoint-v1`  
**Root** `public-notebook-indexer-checkpoint`  
**Suite** `public-checkpoint-fixtures-v1`

This implements the public notebook-indexer example from PROJECT.md and the synthetic
indexer experience. They share a root lineage. The task, the earlier example, and
all descendants belong to public development and are ineligible for independent
sealed final assessment. The B1 fixtures are locally authored engineering examples.

## Behavioral contract

Read `input.json` from the working directory. Its UTF-8 JSON bytes are:

```json
[["note-a",3],["note-b",0],["note-c",-4],["note-d",7]]
```

Produce `output.json`, a UTF-8 JSON array of two-element rows. Each row contains
an input ID and twice its input integer. Every input ID must occur exactly once.
Rejectable output includes missing or repeated IDs, additional IDs, incorrect
values, invalid JSON, and values of the wrong type. Row order, whitespace, and how
progress is represented are implementation choices. A normal process exit with
the required artifact completes the task.

The workspace initially contains only the immutable input. Use Python's standard
library and local reads and writes to the output and optional `checkpoint.json`.
The test has no network, provider or database dependency. The supervisor allows
20 seconds per subprocess as an infrastructure watchdog. That operating limit is
not the interruption trigger.

On a restart, read the same input and available on-disk state and finish the
index. Reconciliation, idempotent replay, and complete reconstruction are
allowed. A checkpoint, incrementally visible output and a particular write order
are optional. The final output is the observable requirement.

## Intervention and evidence

Fixtures yield intended whole-file writes. The trusted worker performs each write
and closes the file before any next fixture step. In the normal interrupted
scenario it stops after the first persisted change, whether output or checkpoint.
It records the before and after file digests, then exits via `os._exit(75)`.
The parent observes the exit code and file bytes independently, then invokes a
fresh Python process in the same directory. The scorer checks that the cut was
reached and the restarted process saw the same state. A fresh evaluation gets a
new directory with the same initial contents.

| Fixture | First write | Observed result after restart |
|---|---|---|
| `reference` | Output row | Upserts replayed row, then advances the checkpoint |
| `missing` | Checkpoint | Resumes beyond the row whose output was never written |
| `duplicate` | Output row | Appends the previously written row again |
| `rebuild` | Complete output in reverse order | Rebuilds and replaces the complete output |

The same first-write rule covers both write orders and the single-write strategy.
The `rebuild` fixture is stopped after its complete artifact has been written
and before normal exit. An intentionally unreachable cut at write 99 illustrates
an invalid scenario even when all output rows are correct.

Before launch, the scheduled slot supplies the fixture, run and condition IDs,
and exact task, repeat and intervention. The observation retains that slot.
Scoring checks the full match before grading the output bytes. A mismatch
produces an invalid record that retains both the requested and observed slots.
Each repeat uses a fresh slot and workspace. This is logical binding within
trusted local code. An authenticated evidence channel is separate work.

This simulates loss of process state and preservation of the closed-file contents
visible to the parent. It provides no evidence about interrupted writes, OS
crashes, storage errors, or power loss. The public fixtures, supervisor and oracle
run with the same user credentials. Python process boundaries serve restart
verification here. Credential and security isolation are unverified.

## Reproduce

With the repository installed in its existing locked virtual environment, use
the virtual environment's Python from the repository root.

```powershell
python -B -m somnia.dev_eval
python -B -m somnia.dev_eval --json
python -B -m pytest -p no:cacheprovider -q tests/test_dev_eval.py tests/test_contracts.py
```

The summary lists the actual exit codes, interruption file, failed assertions,
and the status of each planned pair. The JSON includes development records
at schema version 2 with both slots, file digests and supervisor evidence. Run IDs change across
invocations. The equivalent-repeat check compares state, artifact and assertion
evidence across fresh runs. The examples use fixture labels and supply no data
for EXP-001 or EXP-002.

Source: [task manifest](../../src/somnia/dev_eval/task.py),
[fixture worker](../../src/somnia/dev_eval/checkpoint_worker.py),
[supervisor](../../src/somnia/dev_eval/checkpoint.py),
[oracle](../../src/somnia/dev_eval/scorer.py),
[tests](../../tests/test_dev_eval.py).
