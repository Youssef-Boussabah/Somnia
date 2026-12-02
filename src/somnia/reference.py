"""Reference-run admission, lease, ordered recording, blocking, acyclic finalization and recovery (A2.1).

Lifecycle (non-resumable): admitted -> running -> finalizing -> completed | task_failed | infrastructure_failed,
or running -> blocked -> (operator close) finalizing -> infrastructure_failed/operator_closed_while_blocked.
There is no blocked -> running and no resumption of an interrupted agent loop: recovery takes a new fence and
either blocks on an unresolved provider call, finalizes infrastructure_failed/lease_lost, or completes an already
frozen finalization intent.

Acyclic finalization: (1) freeze the verified pre-terminal prefix 1..N and record the intent; (2) build the
manifest M referencing the prefix; (3) build the result R referencing M and the prefix; (4) append terminal
event N+1 whose artifact is R; (5) commit terminal status, R/M pointers and the final head on the owner row in
the same transaction. R and M never contain their own digest or the terminal event's digest. The owner row is
the authority for the committed terminal head.

A2.1-R01 corrections (DECISIONS D071-D076):
  * execution binding: before claiming, the worker re-verifies the runner it actually executes, its frozen-script
    mock adapter and a private copy of its gateway configuration against the admitted request, and binds the
    result to the run at claim. Reservations must match the bound gateway (database), the manifest is built from
    the binding, and labelled fault-injection adapters are recorded as such;
  * every event of a reference session is appended through an authorized writer (``_authorize``) whose role,
    fence and worker the database checks against the lease; action events carry their fence and worker;
  * a monotonic whole-run deadline stops agent advancement independently of the provider and of lease renewal;
  * the worker owns its connections, stops its heartbeat within a bound, and turns unexpected errors into a
    recorded, recoverable state;
  * the terminal verifier checks the A2.1 semantic relationships, not only the hash chain.

This module is A2.1 infrastructure. The lifecycle driver below (``ReferenceWorker``) performs bounded mock
inference through the existing gateway and stops at a declared limit; it is NOT the A2.2 reference agent.
"""

from __future__ import annotations

import json
import platform
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from . import budget
from .artifacts import ArtifactStore
from .contracts import GatewayConfig
from .db import connect as db_connect
from .errors import (AdmissionRejected, BudgetExceeded, DeadlineExceeded, ExecutionConfigurationRejected,
                     IntegrityFailure, LeaseLost, LeaseUnavailable, OperatorActionRequired, ReferenceLifecycleViolation,
                     translating)
from .events import open_session, record_event, verify_session_chain
from .gateway import ModelGateway, ReferenceCallContext, lock_logical_request
from .hashing import hash_obj, sha256_text
from .interfaces import ProviderNotSent
from .mock import approx_tokens
from .public_tasks import PINNED_TASKS
from .reference_contracts import (AccountingRef, AccountingSnapshot, ArtifactRef, CodeProvenance, DocumentRef,
                                  EventPrefix, KnowledgeBinding, Measures, ModelBinding, Observation,
                                  ReferenceRunRequest, ReferenceRunResult, RunManifest, RunnerConfig, RunTiming,
                                  RuntimeEffective, SeedOutcome, TaskBinding, ToolProfile, TERMINATIONS)
from .reference_profile import (HARNESS_LIMITS, SANDBOX_LIMITS, TEMPLATE_ID, TEMPLATE_TEXT, FrozenScriptMockProvider,
                                LoadedRunner)
from .wire import WireError, document_digest, model_bytes, model_digest, parse_model, sha256_hex

TERMINAL = ("completed", "task_failed", "infrastructure_failed")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
_TS = "to_char({} AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"Z\"')"
LABELS = ("a2.1-lifecycle-demonstration", "development_only", "mock_model", "no_sandbox")
BINDING_SCHEMA = "somnia-reference-execution-binding-v1"
RECORD_PHASES = ("store_prompt", "record")   # worker errors in these phases are evidence-recording failures
# Where a whole-run deadline met a turn's provider call (A2.1-R02; run.deadline_exceeded payload "provider_call"):
DEADLINE_CALL_STAGES = ("before_admission", "before_permit", "before_permit_commit", "not_dispatched_after_permit",
                        "pending")

Hook = Callable[[str, dict], None]


class RecorderFailure(Exception):
    """The ordered recorder could not append; execution must stop rather than continue unrecorded."""


def _ts(col: str) -> str:
    return _TS.format(col)


def _authorize(conn: psycopg.Connection, run_id: UUID | str, role: str, fence: int, worker: str) -> None:
    """Declare, for the current transaction only, which writer appends to the run's session (A2.1-R01/A21-R04).
    The database checks the role's event types and, for worker/recovery/finalization, the live fenced lease."""
    if "|" in str(worker) or "|" in role:
        raise ValueError("writer identities may not contain '|'")
    conn.execute("SELECT set_config('somnia.reference_event_writer', %s, true)", (f"{run_id}|{role}|{fence}|{worker}",))


# ================================================================ admission
@dataclass(frozen=True)
class AdmissionReceipt:
    run_id: UUID
    request_sha256: str
    session_id: UUID
    created: bool  # False: exact duplicate admission returned the prior receipt; no new run or worker


def _record_rejection(conn: psycopg.Connection, reason: str, *, project_id: UUID | None, envelope_id: UUID | None,
                      run_id: str | None, digest: str | None) -> None:
    with conn.transaction():
        pid = project_id if project_id and conn.execute("SELECT 1 FROM projects WHERE id = %s",
                                                        (project_id,)).fetchone() else None
        eid = envelope_id if envelope_id and conn.execute("SELECT 1 FROM budget_envelopes WHERE id = %s",
                                                          (envelope_id,)).fetchone() else None
        conn.execute("INSERT INTO reference_admission_rejections (project_id, envelope_id, run_id, request_sha256,"
                     " reason) VALUES (%s, %s, %s, %s, %s)", (pid, eid, run_id, digest, reason))


def _cas(artifacts: ArtifactStore, ref: ArtifactRef) -> bytes:
    if ref.store != "learner_cas":
        raise IntegrityFailure("learner-side admission resolves only learner_cas references")
    return artifacts.get(ref.sha256, byte_length=ref.byte_length)


def _verify_against_runner(artifacts: ArtifactStore, req: ReferenceRunRequest, runner: LoadedRunner) -> str | None:
    """Verify the request against what the runner actually loaded. Returns a rejection code, or None."""
    if req.requested_seed is not None:
        return "invalid_request"          # the A2 mock is deterministic; a requested seed is not honoured
    if req.knowledge.mode != "none":
        return "knowledge_rejected"       # frozen-export knowledge admission is deferred to A2.2
    pinned = PINNED_TASKS.get(req.public_task_id)
    if pinned is None or pinned[1] != req.public_task_sha256:
        return "invalid_request"
    manifest, _ = pinned
    try:
        if _cas(artifacts, req.task.artifact) != model_bytes(manifest):
            return "invalid_request"
        if len(req.public_inputs) != 1:
            return "invalid_request"
        inp = req.public_inputs[0]
        if inp.path != "input.json" or inp.artifact.sha256 != manifest.input_sha256:
            return "invalid_request"
        _cas(artifacts, inp.artifact)
        sub = req.submission.files
        if len(sub) != 1 or (sub[0].path, sub[0].encoding, sub[0].media_type, sub[0].required) != (
                manifest.submission_path, "utf-8", "text/x-python; charset=utf-8", True):
            return "invalid_request"
        tool_bytes, cfg_bytes = _cas(artifacts, req.tool_profile.artifact), _cas(artifacts, req.runner_config.artifact)
        if (parse_model(ToolProfile, tool_bytes) != runner.tool_profile
                or parse_model(RunnerConfig, cfg_bytes) != runner.runner_config):
            return "config_mismatch"
    except (IntegrityFailure, WireError):
        return "config_mismatch" if req.task.canonical_sha256 == req.public_task_sha256 else "invalid_request"
    if (req.tool_profile.canonical_sha256, req.runner_config.canonical_sha256, req.gateway_config_sha256,
            req.capabilities_sha256, req.image_id, req.model) != (
            runner.tool_profile_sha256, runner.runner_config_sha256, runner.gateway_config_sha256,
            runner.capabilities_sha256, runner.capabilities.image_id, runner.model):
        return "config_mismatch"
    lim, caps = req.limits, runner.capabilities
    sandbox_tools = any(t.execution == "sandbox" for t in runner.tool_profile.tools)
    if sandbox_tools and caps.sandbox == "absent":
        return "unsupported_limit"
    for name in HARNESS_LIMITS:
        if name not in caps.enforced:
            return "unsupported_limit"
    for name in SANDBOX_LIMITS:
        if name not in caps.enforced and not (name in caps.not_exercised and not sandbox_tools):
            return "unsupported_limit"
    if lim.max_tool_requests > 0 and not runner.tool_profile.tools:
        return "invalid_request"
    if (lim.max_output_tokens_per_call != runner.gateway.max_output_tokens
            or lim.max_input_tokens_per_call > runner.gateway.max_input_tokens):
        return "config_mismatch"
    return None


def admit(conn: psycopg.Connection, artifacts: ArtifactStore, runner: LoadedRunner, *, request_bytes: bytes,
          expected_request_sha256: str, project_id: UUID, envelope_id: UUID, slot_commitment: str,
          attempt_no: int = 1) -> AdmissionReceipt:
    """Admit a solve request once, against the scheduler's independently supplied commitment.

    ``project_id``/``envelope_id``/``slot_commitment``/``attempt_no`` are trusted scheduler parameters, not request
    fields. ``slot_commitment`` is an opaque SHA-256 of the scheduler's assignment: one admitted execution per
    slot. ``attempt_no`` must be 1: cross-attempt technical retry is not implemented in A2.1 and is refused rather
    than admitted into a fresh execution namespace. Rejections are recorded (stable code, no request text) and
    raise AdmissionRejected; no run, session, event or hold is created and no funds are taken."""
    def reject(reason: str, run_id: str | None = None, digest: str | None = None):
        _record_rejection(conn, reason, project_id=project_id, envelope_id=envelope_id, run_id=run_id, digest=digest)
        raise AdmissionRejected(reason)

    try:
        req = parse_model(ReferenceRunRequest, request_bytes)
    except WireError:
        reject("invalid_request")
    canonical = model_bytes(req)
    digest = sha256_hex(canonical)
    rid = req.run_id
    if not (isinstance(expected_request_sha256, str) and HEX64.match(expected_request_sha256)) \
            or digest != expected_request_sha256:
        reject("commitment_mismatch", rid, digest)
    if attempt_no != 1:
        reject("retry_not_implemented", rid, digest)
    if not (isinstance(slot_commitment, str) and HEX64.match(slot_commitment)):
        reject("invalid_request", rid, digest)
    env = conn.execute("SELECT project_id, unit FROM budget_envelopes WHERE id = %s", (envelope_id,)).fetchone()
    if env is None or env["project_id"] != project_id or env["unit"] != "MOCK_MICRO":
        reject("project_envelope_mismatch", rid, digest)
    problem = _verify_against_runner(artifacts, req, runner)
    if problem:
        reject(problem, rid, digest)

    outcome: tuple[str, Any] | None = None
    with translating(), conn.transaction():
        # Serialize admissions of the same run id and of the same slot (fixed order: run, then slot).
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 5))", (f"reference-run:{rid}",))
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 5))", (f"reference-slot:{slot_commitment}",))
        ex = conn.execute("SELECT request_sha256, project_id, envelope_id, slot_commitment, session_id"
                          " FROM reference_runs WHERE id = %s", (rid,)).fetchone()
        if ex is not None:
            if (ex["request_sha256"], ex["project_id"], ex["envelope_id"], ex["slot_commitment"]) == (
                    digest, project_id, envelope_id, slot_commitment):
                outcome = ("duplicate", AdmissionReceipt(UUID(rid), digest, ex["session_id"], False))
            else:
                outcome = ("reject", "identity_conflict")
        elif conn.execute("SELECT 1 FROM execution_owners WHERE id = %s", (rid,)).fetchone() is not None:
            outcome = ("reject", "identity_conflict")
        elif conn.execute("SELECT 1 FROM reference_runs WHERE slot_commitment = %s",
                          (slot_commitment,)).fetchone() is not None:
            outcome = ("reject", "slot_already_admitted")
        else:
            req_sha = artifacts.put(conn, canonical, media_type="application/json", origin="derived", durable=True)
            sid = open_session(conn, project_id, partition="development", origin="mock", purpose="experience",
                               agent_config_hash=runner.runner_config_sha256, label=f"reference-run {rid}")
            conn.execute("INSERT INTO execution_owners (id, kind, project_id, envelope_id) VALUES (%s, 'reference', %s, %s)",
                         (rid, project_id, envelope_id))
            conn.execute(
                "INSERT INTO reference_runs (id, project_id, envelope_id, session_id, request_sha256, request_artifact,"
                " slot_commitment, attempt_no, partition, observation_kind, status)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, 1, 'development', 'mock_model_development', 'admitted')",
                (rid, project_id, envelope_id, sid, digest, req_sha, slot_commitment))
            _authorize(conn, rid, "admission", 0, "-")
            record_event(conn, session_id=sid, seq=1, event_type="run.admitted",
                         payload={"request_sha256": digest, "public_task_id": req.public_task_id,
                                  "observation_kind": req.observation_kind, "partition": req.partition},
                         idempotency_key=f"{rid}:run.admitted:1", artifact_sha256=req_sha)
            outcome = ("created", AdmissionReceipt(UUID(rid), digest, sid, True))
    if outcome[0] == "reject":
        reject(outcome[1], rid, digest)
    return outcome[1]


def load_request(conn: psycopg.Connection, artifacts: ArtifactStore, run_id: UUID) -> ReferenceRunRequest:
    row = conn.execute("SELECT request_artifact, request_sha256 FROM reference_runs WHERE id = %s",
                       (run_id,)).fetchone()
    if row is None:
        raise LookupError(f"unknown reference run {run_id}")
    data = artifacts.get(row["request_artifact"])
    req = parse_model(ReferenceRunRequest, data)
    if sha256_hex(model_bytes(req)) != row["request_sha256"]:
        raise IntegrityFailure(f"admitted request bytes of {run_id} do not match the admitted commitment")
    return req


# ================================================================ execution binding (A2.1-R01 / A21-R01)
@dataclass(frozen=True)
class ExecutionPlan:
    """The verified executing configuration of one run: the admitted request, the binding recorded at claim and
    the worker's PRIVATE gateway configuration (a copy no caller-held object can alter)."""
    request: ReferenceRunRequest
    binding: dict[str, Any]
    binding_sha256: str
    gateway: GatewayConfig


def verify_execution(conn: psycopg.Connection, artifacts: ArtifactStore, run_id: UUID, runner: LoadedRunner,
                     provider: FrozenScriptMockProvider) -> ExecutionPlan:
    """Re-verify, before any claim, reservation or send, that the runner, provider, script and gateway that will
    actually execute are exactly those the request was admitted with. Raises ExecutionConfigurationRejected; the
    run then stays admitted and untouched. Stores the script snapshot in the CAS (its digest is its address)."""
    req = load_request(conn, artifacts, run_id)
    problem = _verify_against_runner(artifacts, req, runner)
    if problem:
        raise ExecutionConfigurationRejected(problem, "the executing runner differs from the admitted request")
    if not isinstance(provider, FrozenScriptMockProvider):
        raise ExecutionConfigurationRejected("provider_not_frozen", "only the frozen-script mock adapter may execute")
    if (provider.name, provider.is_mock, provider.unit) != (req.model.provider_id, True, "MOCK_MICRO") \
            or (runner.gateway.provider, runner.gateway.unit) != (provider.name, provider.unit):
        raise ExecutionConfigurationRejected("provider_mismatch", "provider identity differs from the admitted binding")
    if provider.script_sha256 != req.model.script_sha256:
        raise ExecutionConfigurationRejected("script_mismatch", "the executing mock script differs from the admitted one")
    gateway = GatewayConfig.model_validate_json(runner.gateway.model_dump_json())  # private, re-parsed copy
    gw_json = gateway.model_dump(mode="json")
    if document_digest(gw_json) != req.gateway_config_sha256 or gateway.model != req.model.model_id:
        raise ExecutionConfigurationRejected("gateway_mismatch", "the executing gateway differs from the admitted one")
    stored = artifacts.put(conn, provider.script_snapshot, media_type="application/json", origin="synthetic",
                           durable=True)
    if stored != provider.script_sha256:
        raise IntegrityFailure("mock script snapshot did not store under its own digest")
    binding = {
        "schema": BINDING_SCHEMA, "request_sha256": sha256_hex(model_bytes(req)),
        "runner_config_sha256": runner.runner_config_sha256, "tool_profile_sha256": runner.tool_profile_sha256,
        "capabilities_sha256": runner.capabilities_sha256, "gateway_config": gw_json,
        "gateway_config_sha256": document_digest(gw_json), "model": runner.model.model_dump(mode="json"),
        "script_sha256": provider.script_sha256, "limits_sha256": model_digest(req.limits),
        "provider": {"name": provider.name, "is_mock": True, "unit": provider.unit},
        "adapter": {"kind": "frozen_mock_script" if provider.fault_injection is None else "fault_injection",
                    "label": provider.fault_injection},
    }
    return ExecutionPlan(req, binding, document_digest(binding), gateway)


# ================================================================ provenance of the executing code
def capture_code_provenance(root: Path | None = None) -> dict[str, Any]:
    """Git commit, dirty flag and dirty-tree digest, lock digest, Python and platform -- observed, or explicitly
    unavailable. The dirty digest covers tracked changes against HEAD and untracked non-ignored files:
    canonical [{path, state, sha256|null}] sorted by path. No network access."""
    root = root or Path(__file__).resolve().parents[2]
    lock = root / "uv.lock"
    base = {"python_version": platform.python_version(), "platform": platform.platform(terse=True)[:128],
            "uv_lock_sha256": sha256_hex(lock.read_bytes()) if lock.is_file() else None}
    unavailable = {**base, "status": "unavailable", "commit": None, "dirty": None, "dirty_tree_sha256": None}
    if not (root / ".git").exists():
        return {**unavailable, "reason": "not_a_git_checkout"}
    try:
        commit = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, check=True,
                                timeout=30).stdout.decode().strip()
        raw = subprocess.run(["git", "-C", str(root), "status", "--porcelain=v1", "-z", "--untracked-files=all"],
                             capture_output=True, check=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return {**unavailable, "reason": "git_unavailable"}
    entries: dict[str, dict[str, Any]] = {}
    items, i = raw.split(b"\0"), 0
    while i < len(items):
        item = items[i]
        i += 1
        if len(item) < 4:
            continue
        xy, path = item[:2].decode("ascii", "replace"), item[3:].decode("utf-8", "backslashreplace")
        if xy[0] in "RC" and i < len(items):
            old = items[i].decode("utf-8", "backslashreplace")
            i += 1
            if xy[0] == "R":
                entries[old] = {"path": old, "state": "deleted", "sha256": None}
        state = "untracked" if xy == "??" else "deleted" if "D" in xy else "modified"
        f = root / path
        entries[path] = {"path": path, "state": state,
                         "sha256": sha256_hex(f.read_bytes()) if state != "deleted" and f.is_file() else None}
    listing = [entries[k] for k in sorted(entries)]
    return {**base, "status": "observed", "reason": None, "commit": commit, "dirty": bool(listing),
            "dirty_tree_sha256": document_digest(listing) if listing else None}


# ================================================================ lease
def guard(conn: psycopg.Connection, run_id: UUID, fence: int, worker_id: str, *,
          statuses: tuple[str, ...] = ("running",), lock: str = "SHARE") -> dict[str, Any]:
    """Database-clock lease check, inside the caller's transaction, holding the owner row lock."""
    row = conn.execute(
        f"SELECT status, fence, lease_owner, session_id, lease_expires_at > clock_timestamp() AS live"
        f" FROM reference_runs WHERE id = %s FOR {'UPDATE' if lock == 'UPDATE' else 'SHARE'}", (run_id,)).fetchone()
    if row is None or row["status"] not in statuses or row["fence"] != fence or row["lease_owner"] != worker_id \
            or not row["live"]:
        raise LeaseLost(f"worker {worker_id} (fence {fence}) does not hold reference run {run_id}")
    return row


def claim(conn: psycopg.Connection, run_id: UUID, worker_id: str, ttl_s: float, provenance: dict[str, Any],
          plan: ExecutionPlan) -> int:
    """admitted -> running, exactly once (non-resumable), binding the verified execution configuration (write-once).
    Records ``run.started`` (fence, worker, binding digest) in the same transaction."""
    if "|" in worker_id:
        raise ValueError("worker ids may not contain '|'")
    with translating(), conn.transaction():
        row = conn.execute(
            "UPDATE reference_runs SET status = 'running', fence = fence + 1, lease_owner = %s,"
            " lease_expires_at = clock_timestamp() + make_interval(secs => %s), started_at = clock_timestamp(),"
            " runtime_provenance = %s, execution_binding = %s, execution_binding_sha256 = %s"
            " WHERE id = %s AND status = 'admitted' RETURNING fence, session_id",
            (worker_id, ttl_s, Jsonb(provenance), Jsonb(plan.binding), plan.binding_sha256, run_id)).fetchone()
        if row is None:
            st = conn.execute("SELECT status FROM reference_runs WHERE id = %s", (run_id,)).fetchone()
            if st is None:
                raise LookupError(f"unknown reference run {run_id}")
            raise LeaseUnavailable(f"reference run is {st['status']}; A2 reference runs are claimed once and never"
                                   " resumed")
        _authorize(conn, run_id, "worker", row["fence"], worker_id)
        record_event(conn, session_id=row["session_id"], seq=2, event_type="run.started",
                     payload={"fence": row["fence"], "worker": worker_id,
                              "execution_binding_sha256": plan.binding_sha256},
                     idempotency_key=f"{run_id}:run.started:1")
    return row["fence"]


class LeaseKeeper:
    """Renews the lease from its OWN database connection while a long bounded step runs on the main one.

    The renewal connection has statement and lock timeouts of one lease TTL, so a renewal can never wait longer
    than the lease it renews. ``stop`` is bounded: it waits briefly, then cancels a renewal that is still waiting in
    the database, and reports whether the thread ended (``stopped_cleanly``)."""

    def __init__(self, connect: Callable[[], psycopg.Connection], run_id: UUID, fence: int, worker_id: str,
                 ttl_s: float, interval_s: float | None = None):
        self.connect, self.run_id, self.fence, self.worker_id, self.ttl = connect, run_id, fence, worker_id, ttl_s
        self.interval = interval_s if interval_s is not None else max(ttl_s / 3, 0.05)
        self.lost, self._stop = threading.Event(), threading.Event()
        self.renewals = 0
        self.error: str | None = None  # why renewal stopped (diagnostic; never evidence of cause)
        self.stopped_cleanly: bool | None = None
        self._conn: psycopg.Connection | None = None
        self._thread = threading.Thread(target=self._run, name=f"lease-{run_id}", daemon=True)

    def start(self) -> LeaseKeeper:
        self._thread.start()
        return self

    def _run(self) -> None:
        try:
            conn = self.connect()
        except Exception as exc:  # noqa: BLE001
            self.error = f"connect: {type(exc).__name__}"
            self.lost.set()
            return
        self._conn = conn
        try:
            ms = f"{max(int(self.ttl * 1000), 1)}ms"
            conn.execute("SELECT set_config('statement_timeout', %s, false), set_config('lock_timeout', %s, false)",
                         (ms, ms))
            while not self._stop.wait(self.interval):
                row = conn.execute(
                    "UPDATE reference_runs SET lease_expires_at = clock_timestamp() + make_interval(secs => %s)"
                    " WHERE id = %s AND fence = %s AND lease_owner = %s AND status IN ('running', 'finalizing')"
                    " AND lease_expires_at > clock_timestamp() RETURNING id",
                    (self.ttl, self.run_id, self.fence, self.worker_id)).fetchone()
                if row is None:
                    self.error = "lease no longer held"
                    self.lost.set()
                    return
                self.renewals += 1
        except psycopg.Error as exc:
            self.error = f"{type(exc).__name__}: {exc}"[:300]
            self.lost.set()
        finally:
            conn.close()

    def stop(self, wait_s: float = 1.0) -> bool:
        self._stop.set()
        self._thread.join(wait_s)
        if self._thread.is_alive() and self._conn is not None:
            try:  # a renewal is waiting inside the database: cancel it rather than wait for its timeout
                self._conn.cancel_safe(timeout=5.0)
            except Exception:  # noqa: BLE001
                pass
            self._thread.join(5.0)
        self.stopped_cleanly = not self._thread.is_alive()
        return self.stopped_cleanly


# ================================================================ ordered recorder
class Recorder:
    """Appends ordered, idempotent action events to the run's session, each under a database-clock lease check and
    the declared worker writer. Event identity is stable per logical action: ``{run}:{event_type}:{ordinal}``; each
    payload carries the writer's fence and worker (checked by the database against the lease)."""

    def __init__(self, conn: psycopg.Connection, run_id: UUID, session_id: UUID, fence: int, worker_id: str,
                 fault: Callable[[str], None] | None = None):
        self.conn, self.run_id, self.session_id, self.fence, self.worker_id = conn, run_id, session_id, fence, worker_id
        self.fault = fault
        last = conn.execute("SELECT max(seq) AS m FROM events WHERE session_id = %s", (session_id,)).fetchone()["m"]
        self.next_seq = (last or 0) + 1

    def append(self, event_type: str, payload: dict[str, Any], ordinal: str, artifact: str | None = None) -> None:
        try:
            if self.fault is not None:
                self.fault(event_type)
            with translating(), self.conn.transaction():
                guard(self.conn, self.run_id, self.fence, self.worker_id)
                _authorize(self.conn, self.run_id, "worker", self.fence, self.worker_id)
                rec = record_event(self.conn, session_id=self.session_id, seq=self.next_seq, event_type=event_type,
                                   payload={**payload, "fence": self.fence, "worker": self.worker_id},
                                   idempotency_key=f"{self.run_id}:{event_type}:{ordinal}", artifact_sha256=artifact)
        except LeaseLost:
            raise
        except Exception as exc:  # anything else: execution must stop rather than continue unrecorded
            raise RecorderFailure(f"{type(exc).__name__}") from exc
        if rec.seq == self.next_seq:
            self.next_seq += 1


# ================================================================ block, finalize, close, recover
def block(conn: psycopg.Connection, run_id: UUID, fence: int, worker_id: str, reason: str, *,
          role: str = "worker") -> None:
    """running -> blocked (non-terminal): the run needs an unresolved provider call. The ledger is untouched."""
    with translating(), conn.transaction():
        row = guard(conn, run_id, fence, worker_id, lock="UPDATE")
        seq = conn.execute("SELECT max(seq) AS m FROM events WHERE session_id = %s",
                           (row["session_id"],)).fetchone()["m"] + 1
        _authorize(conn, run_id, role, fence, worker_id)
        record_event(conn, session_id=row["session_id"], seq=seq, event_type="run.blocked",
                     payload={"reason": reason, "fence": fence, "worker": worker_id},
                     idempotency_key=f"{run_id}:run.blocked:{fence}")
        conn.execute("UPDATE reference_runs SET status = 'blocked', blocked_reason = %s, lease_owner = NULL,"
                     " lease_expires_at = NULL WHERE id = %s AND fence = %s", (reason, run_id, fence))


def _prefix(conn: psycopg.Connection, session_id: UUID) -> tuple[int, str]:
    rows = conn.execute("SELECT seq, event_type FROM events WHERE session_id = %s ORDER BY seq",
                        (session_id,)).fetchall()
    seqs = [r["seq"] for r in rows]
    if not rows or seqs != list(range(1, len(rows) + 1)) or rows[0]["event_type"] != "run.admitted" \
            or any(r["event_type"] == "run.terminated" for r in rows):
        raise ReferenceLifecycleViolation("session prefix is not a contiguous, admitted, unterminated sequence")
    problems = verify_session_chain(conn, session_id)
    if problems:
        raise ReferenceLifecycleViolation(f"session prefix chain is broken: {problems[:3]}")
    head = conn.execute("SELECT event_hash FROM events WHERE session_id = %s AND seq = %s",
                        (session_id, len(rows))).fetchone()["event_hash"]
    return len(rows), head


def begin_finalization(conn: psycopg.Connection, run_id: UUID, *, fence: int, worker_id: str, status: str,
                       termination: str) -> None:
    """Freeze the verified prefix 1..N and record the finalization intent (fenced, live lease)."""
    if termination not in TERMINATIONS[status] or termination == "operator_closed_while_blocked":
        raise ValueError(f"invalid termination {status}/{termination}")
    with translating(), conn.transaction():
        row = guard(conn, run_id, fence, worker_id, lock="UPDATE")
        conn.execute("SELECT 1 FROM sessions WHERE id = %s FOR UPDATE", (row["session_id"],))
        n, head = _prefix(conn, row["session_id"])
        conn.execute("UPDATE reference_runs SET status = 'finalizing', final_status = %s, final_termination = %s,"
                     " prefix_length = %s, prefix_head = %s, ended_at = clock_timestamp() WHERE id = %s AND fence = %s",
                     (status, termination, n, head, run_id, fence))


def _row(conn: psycopg.Connection, run_id: UUID) -> dict[str, Any]:
    return conn.execute(
        f"SELECT *, {_ts('admitted_at')} AS admitted_txt, {_ts('started_at')} AS started_txt,"
        f" {_ts('ended_at')} AS ended_txt FROM reference_runs WHERE id = %s", (run_id,)).fetchone()


def _doc_ref(sha: str, data: bytes) -> DocumentRef:
    return DocumentRef(artifact=ArtifactRef(store="learner_cas", sha256=sha, byte_length=len(data),
                                            media_type="application/json"), canonical_sha256=sha)


def _labels(binding: dict[str, Any]) -> tuple[str, ...]:
    extra = ("fault_injection",) if binding["adapter"]["kind"] == "fault_injection" else ()
    return tuple(sorted(LABELS + extra))


def _binding_matches_request(binding: dict[str, Any] | None, req: ReferenceRunRequest) -> bool:
    return binding is not None and (
        binding.get("runner_config_sha256"), binding.get("tool_profile_sha256"), binding.get("capabilities_sha256"),
        binding.get("gateway_config_sha256"), binding.get("model"), binding.get("script_sha256"),
        binding.get("limits_sha256")) == (
        req.runner_config.canonical_sha256, req.tool_profile.canonical_sha256, req.capabilities_sha256,
        req.gateway_config_sha256, req.model.model_dump(mode="json"), req.model.script_sha256, model_digest(req.limits))


def _unavailable(reason: str) -> Observation:
    return Observation(status="unavailable", value=None, reason=reason)


def _not_applicable(reason: str) -> Observation:
    return Observation(status="not_applicable", value=None, reason=reason)


def _observed(value: int) -> Observation:
    return Observation(status="observed", value=value, reason=None)


A21_EFFECTIVE_RUNTIME = RuntimeEffective(sandbox="absent", image_id=None, base_image_digest=None,
                                         reason="no_sandbox_in_a2_1")
A21_SEED = SeedOutcome(requested=None, effective=None, status="mock_deterministic")
PROVENANCE_FIELDS = ("status", "reason", "commit", "dirty", "dirty_tree_sha256", "uv_lock_sha256", "python_version",
                     "platform")


def _manifest(conn: psycopg.Connection, row: dict[str, Any], req: ReferenceRunRequest) -> RunManifest:
    """The manifest describes the VERIFIED execution: configuration fields come from the execution binding bound at
    claim (which the worker verified against the request), never merely copied from the request."""
    prov = row["runtime_provenance"]
    binding = row["execution_binding"]
    if prov is None or not _binding_matches_request(binding, req):
        raise IntegrityFailure(f"reference run {row['id']} has no execution binding matching its admitted request")
    counts = {r["event_type"]: r["n"] for r in conn.execute(
        "SELECT event_type, count(*) AS n FROM events WHERE session_id = %s AND seq <= %s GROUP BY event_type",
        (row["session_id"], row["prefix_length"])).fetchall()}
    prefix = EventPrefix(store="learner_db", session_id=str(row["session_id"]), length=row["prefix_length"],
                         head_event_hash=row["prefix_head"])
    return RunManifest(
        schema_version=1, run_id=str(row["id"]), request_sha256=row["request_sha256"],
        observation_kind="mock_model_development", labels=_labels(binding),
        code=CodeProvenance(**{k: prov[k] for k in PROVENANCE_FIELDS}),
        task=TaskBinding(task_id=req.public_task_id, public_task_sha256=req.public_task_sha256),
        tool_profile=req.tool_profile, runner_config=req.runner_config,
        gateway_config_sha256=binding["gateway_config_sha256"], capabilities_sha256=binding["capabilities_sha256"],
        model=ModelBinding.model_validate(binding["model"]),
        knowledge=KnowledgeBinding(mode=req.knowledge.mode, skill_set_id=req.knowledge.skill_set_id,
                                   export_digest=req.knowledge.export_digest),
        declared_limits=req.limits, effective_runtime=A21_EFFECTIVE_RUNTIME,
        measures=Measures(
            turns=_observed(counts.get("model.request", 0)), tool_requests=_observed(counts.get("tool.request", 0)),
            workspace_collected_file_bytes=_not_applicable("no_sandbox_in_a2_1"),
            workspace_peak_allocated_bytes=_unavailable("no_instrument"),
            cpu_usage_ms=_unavailable("no_instrument"), pid_limit_hits=_unavailable("no_instrument")),
        timing=RunTiming(admitted_at=row["admitted_txt"], started_at=row["started_txt"], ended_at=row["ended_txt"]),
        seed=A21_SEED, status=row["final_status"], termination=row["final_termination"], submission=(),
        event_prefix=prefix,
        accounting=AccountingRef(schema_version=1, ledger="learner_db", owner_id=str(row["id"]),
                                 envelope_id=str(row["envelope_id"]), unit="MOCK_MICRO", snapshot=None))


def complete_finalization(conn: psycopg.Connection, artifacts: ArtifactStore, run_id: UUID, *, fence: int,
                          worker_id: str, hook: Hook | None = None) -> ReferenceRunResult:
    """Build M and R from the frozen intent, write them durably, then append terminal event N+1 and commit the
    terminal owner row in ONE transaction. Safe to repeat after a crash at any point; never resumes execution."""
    hook = hook or (lambda name, info: None)
    row = _row(conn, run_id)
    if row["status"] in TERMINAL:
        return load_result(conn, artifacts, run_id)
    if row["status"] != "finalizing":
        raise ReferenceLifecycleViolation(f"reference run {run_id} has no finalization intent ({row['status']})")
    req = load_request(conn, artifacts, run_id)
    m_bytes = model_bytes(_manifest(conn, row, req))
    m_sha = artifacts.put(conn, m_bytes, media_type="application/json", origin="derived", durable=True)
    hook("finalize.after_manifest_written", {"manifest": m_sha})
    prefix = EventPrefix(store="learner_db", session_id=str(row["session_id"]), length=row["prefix_length"],
                         head_event_hash=row["prefix_head"])
    result = ReferenceRunResult(
        schema_version=1, run_id=str(run_id), request_sha256=row["request_sha256"],
        observation_kind="mock_model_development", status=row["final_status"], termination=row["final_termination"],
        submitted=(), intake_violations=(), event_prefix=prefix,
        accounting=AccountingRef(schema_version=1, ledger="learner_db", owner_id=str(run_id),
                                 envelope_id=str(row["envelope_id"]), unit="MOCK_MICRO", snapshot=None),
        manifest=_doc_ref(m_sha, m_bytes))
    r_bytes = model_bytes(result)
    r_sha = artifacts.put(conn, r_bytes, media_type="application/json", origin="derived", durable=True)
    hook("finalize.after_result_written", {"result": r_sha})
    if artifacts.get(m_sha) != m_bytes or artifacts.get(r_sha) != r_bytes:  # validated bytes before visibility
        raise IntegrityFailure("finalization documents did not read back exactly")
    with translating(), conn.transaction():
        g = guard(conn, run_id, fence, worker_id, statuses=("finalizing",), lock="UPDATE")
        conn.execute("SELECT 1 FROM sessions WHERE id = %s FOR UPDATE", (g["session_id"],))
        n = conn.execute("SELECT count(*) AS n FROM events WHERE session_id = %s", (g["session_id"],)).fetchone()["n"]
        if n != row["prefix_length"]:
            raise ReferenceLifecycleViolation(f"session has {n} events; the frozen prefix has {row['prefix_length']}")
        _authorize(conn, run_id, "finalization", fence, worker_id)
        rec = record_event(conn, session_id=g["session_id"], seq=row["prefix_length"] + 1, event_type="run.terminated",
                           payload={"status": row["final_status"], "termination": row["final_termination"],
                                    "request_sha256": row["request_sha256"], "prefix_length": row["prefix_length"],
                                    "prefix_head": row["prefix_head"], "result_sha256": r_sha,
                                    "manifest_sha256": m_sha},
                           idempotency_key=f"{run_id}:run.terminated:1", artifact_sha256=r_sha)
        hook("finalize.before_terminal_commit", {"terminal_event": str(rec.event_id)})
        conn.execute(
            "UPDATE reference_runs SET status = final_status, result_artifact = %s, manifest_artifact = %s,"
            " terminal_event_id = %s, terminal_event_hash = %s, final_event_count = %s, finished_at = clock_timestamp(),"
            " lease_owner = NULL, lease_expires_at = NULL WHERE id = %s AND fence = %s",
            (r_sha, m_sha, rec.event_id, rec.event_hash, row["prefix_length"] + 1, run_id, fence))
    return result


def finalize(conn: psycopg.Connection, artifacts: ArtifactStore, run_id: UUID, *, fence: int, worker_id: str,
             status: str, termination: str, hook: Hook | None = None) -> ReferenceRunResult:
    begin_finalization(conn, run_id, fence=fence, worker_id=worker_id, status=status, termination=termination)
    return complete_finalization(conn, artifacts, run_id, fence=fence, worker_id=worker_id, hook=hook)


def close_blocked(conn: psycopg.Connection, artifacts: ArtifactStore, run_id: UUID, *, actor: str, reason: str,
                  ttl_s: float = 30.0, hook: Hook | None = None) -> ReferenceRunResult:
    """Operator close of a BLOCKED run: terminal infrastructure_failed/operator_closed_while_blocked. Outstanding
    requests, billing evidence and liabilities are left exactly as they are; closing never authorizes a resend
    or a retry."""
    if not actor.strip() or not reason.strip():
        raise ValueError("an operator close needs an actor and a reason")
    if "|" in actor:
        raise ValueError("operator actor names may not contain '|'")
    worker = f"operator:{actor}"
    with translating(), conn.transaction():
        row = conn.execute("SELECT status, fence, session_id FROM reference_runs WHERE id = %s FOR UPDATE",
                           (run_id,)).fetchone()
        if row is None or row["status"] != "blocked":
            raise ReferenceLifecycleViolation(f"only a blocked reference run can be closed ({row and row['status']})")
        conn.execute("SELECT 1 FROM sessions WHERE id = %s FOR UPDATE", (row["session_id"],))
        n, _ = _prefix(conn, row["session_id"])
        _authorize(conn, run_id, "operator_close", row["fence"], "-")
        rec = record_event(conn, session_id=row["session_id"], seq=n + 1, event_type="run.closed",
                           payload={"actor": actor, "reason": reason}, idempotency_key=f"{run_id}:run.closed:1")
        fence = row["fence"] + 1
        conn.execute(
            "UPDATE reference_runs SET status = 'finalizing', blocked_reason = NULL, fence = %s, lease_owner = %s,"
            " lease_expires_at = clock_timestamp() + make_interval(secs => %s), final_status = 'infrastructure_failed',"
            " final_termination = 'operator_closed_while_blocked', prefix_length = %s, prefix_head = %s,"
            " ended_at = clock_timestamp(), close_actor = %s, close_reason = %s WHERE id = %s",
            (fence, worker, ttl_s, n + 1, rec.event_hash, actor, reason, run_id))
    return complete_finalization(conn, artifacts, run_id, fence=fence, worker_id=worker, hook=hook)


def block_reason(conn: psycopg.Connection, owner_id: UUID) -> str | None:
    """Whether the owner has an unresolved provider obligation (in D044-D049 terms), and which."""
    if conn.execute("SELECT 1 FROM reservations WHERE run_id = %s AND state IN ('reserved', 'uncertain')",
                    (owner_id,)).fetchone():
        return "uncertain_billing"
    if conn.execute(
            "SELECT 1 FROM provider_requests q JOIN reservations r ON r.id = q.reservation_id WHERE q.run_id = %s"
            " AND r.state <> 'released' AND NOT EXISTS (SELECT 1 FROM provider_calls c WHERE c.reservation_id ="
            " q.reservation_id) AND NOT EXISTS (SELECT 1 FROM provider_request_abandonments a WHERE"
            " a.reservation_id = q.reservation_id)", (owner_id,)).fetchone():
        return "request_outstanding"
    if conn.execute("SELECT 1 FROM provider_calls c JOIN operator_recorded_responses o ON o.provider_call_id = c.id"
                    " WHERE c.run_id = %s", (owner_id,)).fetchone():
        return "operator_recorded_response"
    return None


def recover(conn: psycopg.Connection, artifacts: ArtifactStore, run_id: UUID, *, worker_id: str,
            ttl_s: float = 30.0, hook: Hook | None = None) -> str:
    """Take over a reference run whose lease expired. Never continues its agent loop.

    running     -> new fence; still-'reserved' holds become 'uncertain' (guarded, so a concurrent late receipt
                   wins); then blocked on any unresolved provider obligation, else infrastructure_failed/lease_lost.
    finalizing  -> new maintenance fence; complete the frozen intent (identical prefix, no new action events).
    Other states are reported unchanged."""
    if "|" in worker_id:
        raise ValueError("worker ids may not contain '|'")
    row = conn.execute("SELECT status, lease_owner IS NULL OR lease_expires_at <= clock_timestamp() AS expired"
                       " FROM reference_runs WHERE id = %s", (run_id,)).fetchone()
    if row is None:
        raise LookupError(f"unknown reference run {run_id}")
    if row["status"] in TERMINAL + ("admitted", "blocked"):
        return row["status"]
    if not row["expired"]:
        raise LeaseUnavailable(f"reference run {run_id} is leased")
    with translating(), conn.transaction():
        taken = conn.execute(
            "UPDATE reference_runs SET fence = fence + 1, lease_owner = %s,"
            " lease_expires_at = clock_timestamp() + make_interval(secs => %s)"
            " WHERE id = %s AND status = %s AND (lease_owner IS NULL OR lease_expires_at <= clock_timestamp())"
            " RETURNING fence, session_id", (worker_id, ttl_s, run_id, row["status"])).fetchone()
        if taken is None:
            raise LeaseUnavailable(f"reference run {run_id} changed hands during recovery")
        fence = taken["fence"]
        if row["status"] == "running":
            conn.execute("UPDATE reservations SET state = 'uncertain', resolution_note = %s"
                         " WHERE run_id = %s AND state = 'reserved'",
                         (f"held by a fenced-out reference worker; marked uncertain by {worker_id}", run_id))
            seq = conn.execute("SELECT max(seq) AS m FROM events WHERE session_id = %s",
                               (taken["session_id"],)).fetchone()["m"] + 1
            _authorize(conn, run_id, "recovery", fence, worker_id)
            record_event(conn, session_id=taken["session_id"], seq=seq, event_type="run.recovered",
                         payload={"fence": fence, "worker": worker_id,
                                  "sandbox_reaped": "not_applicable_no_sandbox"},
                         idempotency_key=f"{run_id}:run.recovered:{fence}")
    if row["status"] == "finalizing":
        complete_finalization(conn, artifacts, run_id, fence=fence, worker_id=worker_id, hook=hook)
        return "finalized"
    reason = block_reason(conn, run_id)
    if reason is not None:
        block(conn, run_id, fence, worker_id, reason, role="recovery")
        return f"blocked:{reason}"
    finalize(conn, artifacts, run_id, fence=fence, worker_id=worker_id, status="infrastructure_failed",
             termination="lease_lost", hook=hook)
    return "finalized:lease_lost"


# ================================================================ read side: results, verification, accounting
def load_result(conn: psycopg.Connection, artifacts: ArtifactStore, run_id: UUID) -> ReferenceRunResult:
    row = conn.execute("SELECT result_artifact FROM reference_runs WHERE id = %s", (run_id,)).fetchone()
    if row is None or row["result_artifact"] is None:
        raise LookupError(f"reference run {run_id} has no committed result")
    return parse_model(ReferenceRunResult, artifacts.get(row["result_artifact"]))


def verify_reference_run(conn: psycopg.Connection, artifacts: ArtifactStore, run_id: UUID, *,
                         expected_request_sha256: str | None = None) -> list[str]:
    """Independently re-check a terminal run.

    Structure: admitted request, full event chain (length, continuity, no gap or suffix), sealed prefix N, single
    terminal event N+1, the committed head on the owner row, the exact result and manifest bytes and their mutual
    consistency, and the absence of circular commitments.

    Semantics (A2.1-R01 / A21-R05): the execution binding against the admitted request; every manifest field against
    the request and the binding; session project/partition/origin/purpose; event types, order, turn numbering,
    identities and fence/worker attribution; observed counters; exact prompt and response bytes; each turn's own
    attempt, reservation, request and provider call (same owner, same turn); and the terminal status and reason
    against the retained evidence. Legitimately incomplete evidence (unknown outcome, late receipt, recorder failure,
    deadline) is accepted where the protocol produces it; nothing missing is invented."""
    p: list[str] = []
    row = _row(conn, run_id)
    if row is None:
        return ["unknown reference run"]
    if row["status"] not in TERMINAL:
        return [f"not terminal ({row['status']})"]
    if expected_request_sha256 is not None and row["request_sha256"] != expected_request_sha256:
        p.append("admitted request digest differs from the scheduler's commitment")
    evs = conn.execute("SELECT id, seq, event_type, artifact_sha256, prev_hash, event_hash, payload, idempotency_key,"
                       " project_id, origin FROM events WHERE session_id = %s ORDER BY seq",
                       (row["session_id"],)).fetchall()
    n = row["prefix_length"]
    if [e["seq"] for e in evs] != list(range(1, len(evs) + 1)):
        p.append("event sequence has a gap")
    if len(evs) != row["final_event_count"]:
        p.append(f"session has {len(evs)} events; the committed head says {row['final_event_count']} (suffix or loss)")
    p += [f"chain: {x}" for x in verify_session_chain(conn, row["session_id"])]
    if not evs or evs[0]["event_type"] != "run.admitted" or evs[0]["artifact_sha256"] != row["request_artifact"]:
        p.append("first event is not the admission of the committed request")
    if [e["seq"] for e in evs if e["event_type"] == "run.terminated"] != [n + 1]:
        p.append("there must be exactly one terminal event, at prefix length + 1")
    by_seq = {e["seq"]: e for e in evs}
    head, term = by_seq.get(n), by_seq.get(n + 1)
    if head is None or head["event_hash"] != row["prefix_head"]:
        p.append("prefix head does not match event N")
    if term is None or (term["id"], term["event_hash"], term["prev_hash"], term["artifact_sha256"]) != (
            row["terminal_event_id"], row["terminal_event_hash"], row["prefix_head"], row["result_artifact"]):
        p.append("terminal event N+1 does not match the owner row's committed head")
    req: ReferenceRunRequest | None = None
    try:
        req = parse_model(ReferenceRunRequest, artifacts.get(row["request_artifact"]))
        if sha256_hex(model_bytes(req)) != row["request_sha256"]:
            p.append("request bytes do not match the admitted commitment")
            req = None
    except (IntegrityFailure, WireError) as exc:
        p.append(f"request bytes unusable: {type(exc).__name__}")
    try:
        r_bytes = artifacts.get(row["result_artifact"])
        m_bytes = artifacts.get(row["manifest_artifact"])
        result = parse_model(ReferenceRunResult, r_bytes)
        manifest = parse_model(RunManifest, m_bytes)
    except (IntegrityFailure, WireError) as exc:
        p.append(f"result/manifest bytes missing, corrupted or invalid: {type(exc).__name__}")
        return p
    prefix = EventPrefix(store="learner_db", session_id=str(row["session_id"]), length=n,
                         head_event_hash=row["prefix_head"])
    if (result.run_id, result.request_sha256, result.status, result.termination) != (
            str(run_id), row["request_sha256"], row["status"], row["final_termination"]):
        p.append("result identity/status disagrees with the owner row")
    if result.event_prefix != prefix or manifest.event_prefix != prefix:
        p.append("result or manifest does not commit to the sealed prefix")
    if result.manifest.canonical_sha256 != row["manifest_artifact"] or sha256_hex(m_bytes) != row["manifest_artifact"]:
        p.append("result does not reference the committed manifest bytes")
    if (manifest.run_id, manifest.request_sha256, manifest.status, manifest.termination) != (
            str(run_id), row["request_sha256"], row["status"], row["final_termination"]):
        p.append("manifest identity/status disagrees with the owner row")
    if str(row["envelope_id"]) != result.accounting.envelope_id or result.accounting != manifest.accounting:
        p.append("accounting reference disagrees")
    if term is not None and (term["payload"].get("result_sha256"), term["payload"].get("manifest_sha256"),
                             term["payload"].get("prefix_head")) != (row["result_artifact"], row["manifest_artifact"],
                                                                     row["prefix_head"]):
        p.append("terminal event payload does not bind result, manifest and prefix")
    for text, own, label in ((r_bytes, row["result_artifact"], "result"), (m_bytes, row["manifest_artifact"], "manifest")):
        if own.encode() in text or row["terminal_event_hash"].encode() in text or (
                label == "manifest" and row["result_artifact"].encode() in text):
            p.append(f"{label} contains a circular commitment")
    if req is not None:
        p += _semantic_problems(conn, artifacts, row, req, result, manifest, [e for e in evs if e["seq"] <= n])
    return p


@dataclass
class _Turn:
    turn: int
    request: dict[str, Any]
    response: dict[str, Any] | None = None


def _is_continue(text: bytes) -> bool:
    try:
        action = json.loads(text.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return False
    return isinstance(action, dict) and action.get("action") == "continue"


def _semantic_problems(conn: psycopg.Connection, artifacts: ArtifactStore, row: dict[str, Any],
                       req: ReferenceRunRequest, result: ReferenceRunResult, manifest: RunManifest,
                       prefix: list[dict[str, Any]]) -> list[str]:
    p: list[str] = []
    rid = str(row["id"])
    lim = req.limits
    # ---- 1. the execution binding is the admitted request's configuration, and is the one recorded at claim
    b = row["execution_binding"]
    if b is None or row["execution_binding_sha256"] != document_digest(b):
        return p + ["execution binding missing, or its digest does not match its content"]
    gw = b.get("gateway_config") or {}
    expected = {"schema": BINDING_SCHEMA, "request_sha256": row["request_sha256"],
                "runner_config_sha256": req.runner_config.canonical_sha256,
                "tool_profile_sha256": req.tool_profile.canonical_sha256,
                "capabilities_sha256": req.capabilities_sha256, "gateway_config_sha256": req.gateway_config_sha256,
                "model": req.model.model_dump(mode="json"), "script_sha256": req.model.script_sha256,
                "limits_sha256": model_digest(req.limits),
                "provider": {"name": req.model.provider_id, "is_mock": True, "unit": "MOCK_MICRO"}}
    for k, v in expected.items():
        if b.get(k) != v:
            p.append(f"execution binding {k} differs from the admitted request")
    if document_digest(gw) != req.gateway_config_sha256 or (gw.get("provider"), gw.get("model"), gw.get("unit"),
                                                             gw.get("max_output_tokens")) != (
            req.model.provider_id, req.model.model_id, "MOCK_MICRO", lim.max_output_tokens_per_call):
        p.append("bound gateway configuration is not the admitted gateway serving the admitted model and limits")
    adapter = (b.get("adapter") or {}).get("kind")
    if adapter not in ("frozen_mock_script", "fault_injection"):
        p.append(f"unknown provider adapter {adapter!r}")
        return p
    try:
        bound = (int(gw["max_input_tokens"]) * int(gw["input_micro_per_token"])
                 + int(gw["max_output_tokens"]) * int(gw["output_micro_per_token"]))
    except (KeyError, TypeError, ValueError):
        return p + ["bound gateway configuration is incomplete"]
    # ---- 2. every manifest field against the admitted request and the verified binding
    prov = row["runtime_provenance"] or {}
    checks = {
        "task": manifest.task == TaskBinding(task_id=req.public_task_id, public_task_sha256=req.public_task_sha256),
        "tool_profile": manifest.tool_profile == req.tool_profile,
        "runner_config": manifest.runner_config == req.runner_config,
        "gateway_config_sha256": manifest.gateway_config_sha256 == b.get("gateway_config_sha256"),
        "capabilities_sha256": manifest.capabilities_sha256 == b.get("capabilities_sha256"),
        "model": manifest.model.model_dump(mode="json") == b.get("model"),
        "knowledge": manifest.knowledge == KnowledgeBinding(mode=req.knowledge.mode,
                                                            skill_set_id=req.knowledge.skill_set_id,
                                                            export_digest=req.knowledge.export_digest),
        "declared_limits": manifest.declared_limits == req.limits,
        "labels": manifest.labels == _labels(b),
        "effective_runtime": manifest.effective_runtime == A21_EFFECTIVE_RUNTIME,
        "seed": manifest.seed == A21_SEED,
        "submission": manifest.submission == () and result.submitted == () and result.intake_violations == (),
        "code": manifest.code.model_dump(mode="json") == {k: prov.get(k) for k in PROVENANCE_FIELDS},
        "timing": (manifest.timing.admitted_at, manifest.timing.started_at, manifest.timing.ended_at) == (
            row["admitted_txt"], row["started_txt"], row["ended_txt"]),
    }
    p += [f"manifest {k} does not match the admitted request, the execution binding or the run record"
          for k, ok in checks.items() if not ok]
    # ---- 3. the session is the run's own development/mock/experience session in its project
    s = conn.execute("SELECT project_id, partition, origin, purpose, agent_config_hash FROM sessions WHERE id = %s",
                     (row["session_id"],)).fetchone()
    if s is None or (s["project_id"], s["partition"], s["origin"], s["purpose"], s["agent_config_hash"]) != (
            row["project_id"], "development", "mock", "experience", req.runner_config.canonical_sha256):
        p.append("session project, partition, origin, purpose or configuration does not match the run")
    if any(e["project_id"] != row["project_id"] or e["origin"] != "mock" for e in prefix):
        p.append("an event is not attributed to the run's project and mock origin")
    # ---- 4. event grammar, identities, turn numbering and fence/worker attribution
    def key_ok(e: dict[str, Any], ordinal: Any) -> bool:
        return e["idempotency_key"] == f"{rid}:{e['event_type']}:{ordinal}"

    if len(prefix) < 2 or prefix[1]["event_type"] != "run.started" or not key_ok(prefix[1], 1) \
            or not key_ok(prefix[0], 1):
        return p + ["the prefix does not begin with the admission and the single claim"]
    started = prefix[1]["payload"]
    f0, w0 = started.get("fence"), started.get("worker")
    if started.get("execution_binding_sha256") != row["execution_binding_sha256"]:
        p.append("run.started does not name the bound execution configuration")

    def by(e: dict[str, Any], fence: Any, worker: Any) -> bool:
        return e["payload"].get("fence") == fence and e["payload"].get("worker") == worker

    turns: list[_Turn] = []
    i = 2
    while i < len(prefix) and prefix[i]["event_type"] in ("model.request", "model.response"):
        e = prefix[i]
        expected_turn = len(turns) + 1
        if e["event_type"] == "model.response" or e["payload"].get("turn") != expected_turn \
                or not key_ok(e, expected_turn):
            p.append(f"event {e['seq']} breaks the request/response turn order (expected request {expected_turn})")
            i += 1
            continue
        t = _Turn(expected_turn, e)
        if i + 1 < len(prefix) and prefix[i + 1]["event_type"] == "model.response":
            r = prefix[i + 1]
            if r["payload"].get("turn") != expected_turn or not key_ok(r, expected_turn):
                p.append(f"event {r['seq']} is not the response of turn {expected_turn}")
            t.response = r
            i += 2
        else:
            i += 1
        turns.append(t)
    for t in turns[:-1]:
        if t.response is None:
            p.append(f"turn {t.turn} has no recorded response, yet a later turn was taken")
    tail = prefix[i:]
    j, stop, recovered, blocked, closed = 0, None, None, None, None
    if j < len(tail) and tail[j]["event_type"] in ("run.stopped", "run.deadline_exceeded", "run.worker_error"):
        stop, j = tail[j], j + 1
    if j < len(tail) and tail[j]["event_type"] == "run.recovered":
        recovered, j = tail[j], j + 1
    if j < len(tail) and tail[j]["event_type"] == "run.blocked":
        blocked, j = tail[j], j + 1
    if j < len(tail) and tail[j]["event_type"] == "run.closed":
        closed, j = tail[j], j + 1
    if j != len(tail):
        p.append(f"unexpected events after the action events: {[e['event_type'] for e in tail[j:]]}")
    worker_events = [prefix[1]] + [x for t in turns for x in (t.request, t.response) if x is not None]
    worker_events += [x for x in (stop,) if x is not None] + ([blocked] if blocked is not None and recovered is None
                                                               else [])
    if any(not by(e, f0, w0) for e in worker_events):
        p.append("an action event is not attributed to the claiming worker's fence")
    if stop is not None and not key_ok(stop, 1):
        p.append("the stop event has an unexpected identity")
    if recovered is not None:
        f1, w1 = recovered["payload"].get("fence"), recovered["payload"].get("worker")
        if not (isinstance(f1, int) and isinstance(f0, int) and f1 > f0) or not key_ok(recovered, f1):
            p.append("run.recovered does not carry a later fence")
        if blocked is not None and not by(blocked, f1, w1):
            p.append("the block after recovery is not attributed to the recovering worker")
    if blocked is not None and not key_ok(blocked, blocked["payload"].get("fence")):
        p.append("run.blocked has an unexpected identity")
    if closed is not None and (blocked is None or not key_ok(closed, 1) or (
            closed["payload"].get("actor"), closed["payload"].get("reason")) != (row["close_actor"], row["close_reason"])):
        p.append("run.closed does not close a recorded block with the recorded operator and reason")
    # ---- 5. observed counters
    if manifest.measures != Measures(
            turns=_observed(len(turns)), tool_requests=_observed(0),
            workspace_collected_file_bytes=_not_applicable("no_sandbox_in_a2_1"),
            workspace_peak_allocated_bytes=_unavailable("no_instrument"), cpu_usage_ms=_unavailable("no_instrument"),
            pid_limit_hits=_unavailable("no_instrument")):
        p.append(f"manifest measures do not match the recorded evidence ({len(turns)} turns, 0 tool requests)")
    # ---- 6. each turn: exact prompt and response bytes, and its own attempt / reservation / request / call
    attempts = {a["turn_ordinal"]: a for a in conn.execute(
        "SELECT a.id, a.turn_ordinal, a.fence, a.worker_id, a.logical_request_key, x.id AS reservation_id,"
        " x.run_id AS x_run, x.envelope_id, x.provider, x.model, x.amount_micro, x.idempotency_key,"
        " x.pricing_snapshot - 'bound' AS pricing, x.state, q.prompt_artifact, q.request_key, q.is_mock,"
        " s.outcome AS permit_outcome, s.reservation_id AS permit_id, s.ended_at AS permit_ended,"
        " (SELECT count(*) FROM provider_calls c WHERE c.reservation_id = x.id) AS call_count"
        " FROM reference_call_attempts a"
        " LEFT JOIN reservations x ON x.reference_call_attempt_id = a.id"
        " LEFT JOIN provider_requests q ON q.reservation_id = x.id"
        " LEFT JOIN provider_request_sends s ON s.reservation_id = x.id WHERE a.run_id = %s", (rid,)).fetchall()}
    turn_numbers = {t.turn for t in turns}
    for k, a in attempts.items():
        if k not in turn_numbers:
            p.append(f"call attempt for turn {k} has no recorded model.request (an unrecorded action)")
        if (a["fence"], a["worker_id"]) != (f0, w0):
            p.append(f"call attempt for turn {k} was not made by the claiming worker")
    script = None
    if adapter == "frozen_mock_script":
        try:
            script = json.loads(artifacts.get(b["script_sha256"]))
        except (IntegrityFailure, ValueError):
            p.append("the bound mock script snapshot is missing or corrupted")
    out_tokens, unparseable = 0, 0
    for t in turns:
        ev = t.request
        prompt = render_prompt(req, t.turn)
        if ev["payload"].get("template_id") != TEMPLATE_ID:
            p.append(f"turn {t.turn} names an unexpected template")
        try:
            if artifacts.get(ev["artifact_sha256"]) != prompt.encode("utf-8"):
                p.append(f"turn {t.turn} prompt is not the admitted request's rendering")
        except (IntegrityFailure, TypeError) as exc:
            p.append(f"turn {t.turn} prompt bytes missing or corrupted: {type(exc).__name__}")
        a = attempts.get(t.turn)
        if a is None:
            if t is not turns[-1] or t.response is not None:
                p.append(f"turn {t.turn} has no call attempt")
            continue
        key = hash_obj({"run": UUID(rid), "stage": f"reference-turn-{t.turn}", "template": TEMPLATE_ID,
                        "provider": gw.get("provider"), "model": gw.get("model"), "prompt": sha256_text(prompt)})
        if (a["logical_request_key"], a["request_key"], a["prompt_artifact"], a["is_mock"]) != (
                key, key, ev["artifact_sha256"], True) \
                or (str(a["x_run"]), a["envelope_id"], a["provider"], a["model"], a["pricing"], a["amount_micro"],
                    a["idempotency_key"]) != (rid, row["envelope_id"], gw.get("provider"), gw.get("model"), gw, bound,
                                              f"{key}:{a['id']}"):
            p.append(f"turn {t.turn} attempt, reservation or request does not match the turn and the bound gateway")
        if t.response is None:
            continue  # unknown outcome, late receipt, recorder failure or deadline: the ledger keeps what exists
        pl = t.response["payload"]
        call = conn.execute(
            "SELECT c.id, c.run_id, c.reservation_id, c.prompt_artifact, c.response_artifact, c.input_tokens,"
            " c.output_tokens, c.provider, c.model, c.is_mock, (o.provider_call_id IS NOT NULL) AS operator_only"
            " FROM provider_calls c LEFT JOIN operator_recorded_responses o ON o.provider_call_id = c.id"
            " WHERE c.reservation_id = %s", (a["reservation_id"],)).fetchone()
        if call is None or (str(call["id"]), str(call["reservation_id"])) != (pl.get("provider_call_id"),
                                                                             pl.get("reservation_id")) \
                or str(call["run_id"]) != rid or call["operator_only"]:
            p.append(f"turn {t.turn} response does not refer to this turn's own gateway receipt")
            continue
        if (call["response_artifact"], call["prompt_artifact"], call["input_tokens"], call["output_tokens"]) != (
                t.response["artifact_sha256"], ev["artifact_sha256"], pl.get("input_tokens"), pl.get("output_tokens")):
            p.append(f"turn {t.turn} response event disagrees with its receipt (bytes or usage)")
        try:
            body = artifacts.get(call["response_artifact"])
        except IntegrityFailure as exc:
            p.append(f"turn {t.turn} response bytes missing or corrupted: {type(exc).__name__}")
            continue
        out_tokens += call["output_tokens"]
        unparseable += 0 if _is_continue(body) else 1
        if script is not None:
            text = json.dumps(script["responses"][TEMPLATE_ID], sort_keys=True, ensure_ascii=False)
            if (body, call["input_tokens"], call["output_tokens"]) != (text.encode("utf-8"), approx_tokens(prompt),
                                                                       approx_tokens(text)):
                p.append(f"turn {t.turn} response is not what the bound mock script produces")
    # ---- 7. the terminal status and reason are supported by the retained evidence
    status, term = row["final_status"], row["final_termination"]
    last = closed or recovered or stop
    kind = "closed" if closed is not None else ("recovered" if recovered is not None and blocked is None else
                                                (stop["event_type"] if stop is not None and blocked is None
                                                 and recovered is None else "none"))
    if stop is not None and stop["event_type"] == "run.deadline_exceeded":
        p += _deadline_call_problems(stop["payload"], attempts, turns)
    if blocked is not None and closed is None:
        p.append("a terminal run ends with an unclosed block")
    stopped_reasons = ("turn_limit", "output_token_limit", "context_limit", "agent_protocol_error",
                       "budget_unavailable", "provider_not_sent")
    if term == "operator_closed_while_blocked":
        ok = kind == "closed"
    elif term == "lease_lost":
        ok = kind == "recovered"
    elif term == "run_watchdog":
        ok = kind == "run.deadline_exceeded" and stop["payload"].get("watchdog_ms") == lim.run_watchdog_ms \
            and isinstance(stop["payload"].get("elapsed_ms"), int) and stop["payload"]["elapsed_ms"] >= lim.run_watchdog_ms
    elif term == "supervisor_error":
        ok = kind == "run.worker_error" and stop["payload"].get("phase") not in RECORD_PHASES
    elif term == "recorder_error":
        ok = kind == "none" or (kind == "run.worker_error" and stop["payload"].get("phase") in RECORD_PHASES)
    elif term in stopped_reasons:
        ok = kind == "run.stopped" and (stop["payload"].get("status"), stop["payload"].get("termination")) == (
            status, term)
        last_t = turns[-1] if turns else None
        if ok and term == "turn_limit":
            ok = len(turns) == lim.max_turns and last_t is not None and last_t.response is not None
        elif ok and term == "output_token_limit":
            ok = out_tokens + lim.max_output_tokens_per_call > lim.max_total_output_tokens
        elif ok and term == "context_limit":
            ok = approx_tokens(render_prompt(req, len(turns) + 1)) > lim.max_input_tokens_per_call
        elif ok and term == "agent_protocol_error":
            cfg = parse_model(RunnerConfig, artifacts.get(req.runner_config.artifact.sha256))
            ok = unparseable > cfg.max_unparseable_actions and last_t is not None and last_t.response is not None
        elif ok and term == "budget_unavailable":
            ok = last_t is not None and last_t.turn not in attempts
        elif ok and term == "provider_not_sent":
            a = attempts.get(last_t.turn) if last_t is not None else None
            ok = a is not None and a["state"] == "released" and a["permit_outcome"] == "not_sent"
    else:
        ok = False
        p.append(f"termination {status}/{term} is not produced by the A2.1 lifecycle driver")
    if not ok and term in TERMINATIONS.get(status, ()):
        p.append(f"termination {status}/{term} is not supported by the retained evidence"
                 f" (ends with {last['event_type'] if last else 'no stop event'})")
    return p


def _deadline_call_problems(payload: dict[str, Any], attempts: dict[int, dict[str, Any]],
                            turns: list[_Turn]) -> list[str]:
    """The deadline's recorded provider_call stage must match the ledger of that turn (A2.1-R02):
    before_admission -> no attempt; before_permit(_commit) -> no permit, hold released as unsent;
    not_dispatched_after_permit -> permit ended 'not_sent', hold released, no receipt; pending -> a permit exists
    (open, or ended by the late outcome); returned_after_deadline -> a receipt exists but no recorded observation."""
    stage, turn = payload.get("provider_call"), payload.get("turn")
    a = attempts.get(turn) if isinstance(turn, int) else None
    own = a is not None and payload.get("reservation_id") in (None, str(a["reservation_id"]))
    observed = any(t.turn == turn and t.response is not None for t in turns)
    if stage == "before_admission":
        ok = a is None
    elif stage in ("before_permit", "before_permit_commit"):
        ok = own and a["permit_id"] is None and a["state"] == "released" and a["call_count"] == 0
    elif stage == "not_dispatched_after_permit":
        ok = own and a["permit_outcome"] == "not_sent" and a["state"] == "released" and a["call_count"] == 0
    elif stage == "pending":
        ok = own and a["permit_id"] is not None
    elif stage == "returned_after_deadline":
        ok = own and a["call_count"] == 1 and not observed
    elif stage in ("none", None):
        ok = True
    else:
        return [f"run.deadline_exceeded records an unknown provider_call stage {stage!r}"]
    return [] if ok else [f"run.deadline_exceeded provider_call {stage!r} is not supported by turn {turn}'s ledger"]


def accounting_snapshot(conn: psycopg.Connection, owner_id: UUID) -> AccountingSnapshot:
    """One consistent, dated, NON-AUTHORITATIVE view of the ledger rows owned by ``owner_id`` (no ancestor
    double counting: sums are taken per reservation, never per envelope)."""
    with conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        q = conn.execute(f"""
            WITH own AS (SELECT * FROM reservations WHERE run_id = %(o)s)
            SELECT {_ts('now()')} AS as_of,
              COALESCE((SELECT array_agg(id::text ORDER BY id::text) FROM own), '{{}}') AS ids,
              COALESCE((SELECT sum(actual_micro) FROM own WHERE state = 'settled'), 0)
                + COALESCE((SELECT sum(d.delta_micro) FROM billing_discrepancies d JOIN own ON own.id = d.reservation_id), 0)
                AS confirmed,
              COALESCE((SELECT sum(amount_micro) FROM own WHERE state IN ('reserved', 'uncertain')), 0) AS ordinary,
              COALESCE((SELECT sum(h.amount_micro) FROM request_residual_holds h JOIN own ON own.id = h.reservation_id
                         WHERE h.released_at IS NULL), 0) AS residual,
              (SELECT count(*) FROM provider_requests pq JOIN own ON own.id = pq.reservation_id WHERE own.state <> 'released'
                 AND NOT EXISTS (SELECT 1 FROM provider_calls c WHERE c.reservation_id = pq.reservation_id)
                 AND NOT EXISTS (SELECT 1 FROM provider_request_abandonments a WHERE a.reservation_id = pq.reservation_id))
                AS outstanding,
              (SELECT count(*) FROM provider_request_sends s JOIN own ON own.id = s.reservation_id
                 WHERE s.ended_at IS NULL) AS open_permits,
              (SELECT count(*) FROM provider_calls c JOIN operator_recorded_responses o ON o.provider_call_id = c.id
                 WHERE c.run_id = %(o)s) AS operator_only,
              (SELECT count(*) FROM billing_discrepancies d JOIN own ON own.id = d.reservation_id
                 WHERE d.status = 'open') AS open_discrepancies
        """, {"o": owner_id}).fetchone()
    # sorting matches the contract's sorted-unique rule (lexical on canonical lowercase UUID text)
    ids = tuple(sorted(q["ids"]))
    return AccountingSnapshot(as_of=q["as_of"], reservation_ids=ids, confirmed_micro=int(q["confirmed"]),
                              ordinary_hold_micro=int(q["ordinary"]), residual_hold_micro=int(q["residual"]),
                              outstanding_request_count=q["outstanding"], open_permit_count=q["open_permits"],
                              operator_only_count=q["operator_only"], open_discrepancy_count=q["open_discrepancies"])


def accounting_ref(conn: psycopg.Connection, run_id: UUID, *, with_snapshot: bool = True) -> AccountingRef:
    row = conn.execute("SELECT envelope_id FROM reference_runs WHERE id = %s", (run_id,)).fetchone()
    return AccountingRef(schema_version=1, ledger="learner_db", owner_id=str(run_id),
                         envelope_id=str(row["envelope_id"]), unit="MOCK_MICRO",
                         snapshot=accounting_snapshot(conn, run_id) if with_snapshot else None)


def status(conn: psycopg.Connection, run_id: UUID) -> dict[str, Any]:
    row = conn.execute(f"SELECT id, status, blocked_reason, final_status, final_termination, fence, lease_owner,"
                       f" {_ts('lease_expires_at')} AS lease_expires_at, prefix_length, final_event_count,"
                       f" result_artifact, manifest_artifact, terminal_event_hash, request_sha256,"
                       f" execution_binding_sha256 FROM reference_runs WHERE id = %s", (run_id,)).fetchone()
    if row is None:
        raise LookupError(f"unknown reference run {run_id}")
    return {k: (str(v) if isinstance(v, UUID) else v) for k, v in row.items()}


# ================================================================ A2.1 lifecycle driver (NOT the reference agent)
def render_prompt(req: ReferenceRunRequest, turn: int) -> str:
    """Deterministic solver-visible rendering: public task text, submission rule, tools and knowledge only.
    No run, envelope, project, slot, scheduler or evaluator identifiers are rendered."""
    task = PINNED_TASKS[req.public_task_id][0]
    sub = req.submission.files[0]
    return TEMPLATE_TEXT.format(task_id=req.public_task_id, task_sha256=req.public_task_sha256,
                                objective=task.objective, contract=task.behavioral_contract,
                                submission=f"{sub.path} ({sub.encoding}, at most {sub.max_bytes} bytes)",
                                tools="none", knowledge="none", turn=turn, max_turns=req.limits.max_turns)


@dataclass
class _LoopState:
    started: float = 0.0
    deadline: float = 0.0
    turn: int = 0
    phase: str = "start"
    late_reservation: Any = None


@dataclass
class _Run:
    conn: psycopg.Connection
    run_id: UUID
    fence: int
    plan: ExecutionPlan
    rec: Recorder | None = None
    st: _LoopState = field(default_factory=_LoopState)


class ReferenceWorker:
    """Claims an admitted reference run, keeps its lease alive from a separate connection, performs bounded mock
    inference through the existing gateway (one attempted call per turn, no in-run resend), records every step in
    order, and finalizes, blocks, or stops at the first lease loss. It never resumes an interrupted run.

    A2.1-R01: the provider is the runner's frozen-script adapter unless a labelled fault-injection subclass of it is
    supplied (tests); the configuration is verified before claim and bound at claim; a monotonic whole-run deadline
    stops agent advancement even while a provider call is pending; the worker closes its connection and stops its
    heartbeat on every path; an unexpected error stops execution and is recorded (``run.worker_error``) before the
    run blocks or finalizes, or, if nothing can be recorded, the lease simply expires for recovery."""

    def __init__(self, connect: Callable[[], psycopg.Connection], artifacts: ArtifactStore, runner: LoadedRunner,
                 provider: FrozenScriptMockProvider | None = None, *, worker_id: str, ttl_s: float = 30.0,
                 heartbeat_s: float | None = None, hook: Hook | None = None,
                 recorder_fault: Callable[[str], None] | None = None):
        if provider is not None and (not getattr(provider, "is_mock", False) or provider.unit != "MOCK_MICRO"):
            raise ValueError("A2 reference runs use only explicitly labelled mock providers (MOCK_MICRO)")
        if provider is not None and not isinstance(provider, FrozenScriptMockProvider):
            raise ValueError("A2 reference runs use the runner's frozen-script mock adapter, or a labelled"
                             " fault-injection subclass of it; an arbitrary mock provider is refused")
        if not worker_id or "|" in worker_id:
            raise ValueError("worker ids must be non-empty and may not contain '|'")
        self.connect, self.artifacts, self.runner = connect, artifacts, runner
        self.provider = provider if provider is not None else runner.provider()
        self.worker_id, self.ttl, self.heartbeat_s = worker_id, ttl_s, heartbeat_s
        self.hook = hook or (lambda name, info: None)
        self.recorder_fault = recorder_fault
        self.late_outcomes: list[dict] = []          # diagnostics of sends that outlived the deadline
        self.late_threads: list[threading.Thread] = []
        self.keeper: LeaseKeeper | None = None

    def join_late(self, timeout: float = 30.0) -> bool:
        """Wait for provider threads that outlived the deadline (tests and demonstrations)."""
        end = time.monotonic() + timeout
        for t in self.late_threads:
            t.join(max(end - time.monotonic(), 0))
        return not any(t.is_alive() for t in self.late_threads)

    def execute(self, run_id: UUID) -> dict[str, Any]:
        conn = self.connect()
        keeper = None
        try:
            plan = verify_execution(conn, self.artifacts, run_id, self.runner, self.provider)
            fence = claim(conn, run_id, self.worker_id, self.ttl, capture_code_provenance(), plan)
            self.hook("worker.after_claim", {"fence": fence})
            keeper = self.keeper = LeaseKeeper(self.connect, run_id, fence, self.worker_id, self.ttl,
                                               self.heartbeat_s).start()
            return self._run(_Run(conn, run_id, fence, plan), keeper)
        finally:
            if keeper is not None:
                keeper.stop()
            conn.close()

    # ------------------------------------------------------------ outcome paths
    def _stop(self, r: _Run, status_: str, termination: str) -> dict[str, Any]:
        r.rec.append("run.stopped", {"status": status_, "termination": termination}, ordinal="1")
        result = finalize(r.conn, self.artifacts, r.run_id, fence=r.fence, worker_id=self.worker_id, status=status_,
                          termination=termination, hook=self.hook)
        return {"status": result.status, "termination": result.termination}

    def _block_or_finalize(self, r: _Run, termination: str, extra: dict[str, Any]) -> dict[str, Any]:
        reason = block_reason(r.conn, r.run_id)
        if reason is not None:
            block(r.conn, r.run_id, r.fence, self.worker_id, reason)
            return {"status": "blocked", "termination": None, "blocked_reason": reason, **extra}
        result = finalize(r.conn, self.artifacts, r.run_id, fence=r.fence, worker_id=self.worker_id,
                          status="infrastructure_failed", termination=termination, hook=self.hook)
        return {"status": result.status, "termination": result.termination, **extra}

    def _at_deadline(self, r: _Run, exc: DeadlineExceeded | None, returned_after: bool) -> dict[str, Any]:
        """Stop agent advancement at the whole-run deadline. A pending send keeps its open permit and its (uncertain)
        hold; its own outcome is recorded when it returns. Nothing is resent and nothing is released for it."""
        st = r.st
        # provider_call (A2.1-R02): where the deadline met this turn's call -- one of DEADLINE_CALL_STAGES
        if exc is not None:
            call = exc.stage if exc.stage in DEADLINE_CALL_STAGES else ("pending" if exc.sent else "unspecified")
        else:
            call = "returned_after_deadline" if returned_after else "none"
        r.rec.append("run.deadline_exceeded",
                     {"turn": st.turn or None, "watchdog_ms": r.plan.request.limits.run_watchdog_ms,
                      "elapsed_ms": int((time.monotonic() - st.started) * 1000), "provider_call": call,
                      "reservation_id": str(exc.reservation_id) if exc is not None and exc.reservation_id else None},
                     ordinal="1")
        return self._block_or_finalize(r, "run_watchdog", {"deadline_exceeded": True, "provider_call": call})

    def _halt(self, r: _Run, exc: Exception) -> dict[str, Any]:
        """Unexpected error: stop, keep accounting truthful (a still-reserved hold is released only if it provably
        was never sent -- no send permit exists; otherwise it becomes uncertain), record ``run.worker_error`` and
        block or finalize. If the run is already finalizing, recovery completes the frozen intent."""
        phase = r.st.phase
        termination = "recorder_error" if phase in RECORD_PHASES else "supervisor_error"
        info = {"error": type(exc).__name__, "phase": phase}
        cur = r.conn.execute("SELECT status FROM reference_runs WHERE id = %s", (r.run_id,)).fetchone()["status"]
        if cur == "finalizing":
            return {"status": "finalization_incomplete", "termination": None, **info}
        with translating(), r.conn.transaction():
            g = guard(r.conn, r.run_id, r.fence, self.worker_id, lock="UPDATE")
            for h in r.conn.execute("SELECT x.id, q.request_key FROM reservations x JOIN provider_requests q"
                                    " ON q.reservation_id = x.id WHERE x.run_id = %s AND x.state = 'reserved'",
                                    (r.run_id,)).fetchall():
                lock_logical_request(r.conn, r.run_id, h["request_key"])
                if r.conn.execute("SELECT 1 FROM provider_request_sends WHERE reservation_id = %s",
                                  (h["id"],)).fetchone() is None:
                    budget.release_unsent(r.conn, h["id"], note=f"worker error ({info['error']}) before the send"
                                                                " permit; nothing was sent")
                else:
                    r.conn.execute("UPDATE reservations SET state = 'uncertain', resolution_note = %s"
                                   " WHERE id = %s AND state = 'reserved'",
                                   (f"worker error ({info['error']}) after the send permit; outcome unknown", h["id"]))
            seq = r.conn.execute("SELECT max(seq) AS m FROM events WHERE session_id = %s",
                                 (g["session_id"],)).fetchone()["m"] + 1
            _authorize(r.conn, r.run_id, "worker", r.fence, self.worker_id)
            record_event(r.conn, session_id=g["session_id"], seq=seq, event_type="run.worker_error",
                         payload={"phase": phase, "error_type": info["error"], "fence": r.fence,
                                  "worker": self.worker_id},
                         idempotency_key=f"{r.run_id}:run.worker_error:1")
        return self._block_or_finalize(r, termination, info)

    def _dispose(self, r: _Run, exc: Exception) -> dict[str, Any]:
        if isinstance(exc, DeadlineExceeded):
            return self._at_deadline(r, exc, False)
        if isinstance(exc, OperatorActionRequired):  # unknown outcome, outstanding, operator-only, frozen tree
            block(r.conn, r.run_id, r.fence, self.worker_id, exc.reason_code)
            return {"status": "blocked", "termination": None, "blocked_reason": exc.reason_code}
        if isinstance(exc, BudgetExceeded):
            return self._stop(r, "infrastructure_failed", "budget_unavailable")
        if isinstance(exc, ProviderNotSent):
            return self._stop(r, "infrastructure_failed", "provider_not_sent")
        if isinstance(exc, RecorderFailure):
            # Stop: no further action events. Finalize directly from the recorded prefix if the DB allows.
            try:
                finalize(r.conn, self.artifacts, r.run_id, fence=r.fence, worker_id=self.worker_id,
                         status="infrastructure_failed", termination="recorder_error", hook=self.hook)
                return {"status": "infrastructure_failed", "termination": "recorder_error"}
            except Exception:  # noqa: BLE001 -- the lease expires; recovery decides
                return {"status": "recorder_failed_unfinalized", "termination": None}
        return self._halt(r, exc)

    def _run(self, r: _Run, keeper: LeaseKeeper) -> dict[str, Any]:
        try:
            return self._loop(r, keeper)
        except LeaseLost:
            return {"status": "lease_lost", "termination": None}  # nothing committed; a successor recovers
        except Exception as exc:  # noqa: BLE001 -- every Exception ends in a defined state (BaseException = death)
            try:
                return self._dispose(r, exc)
            except LeaseLost:
                return {"status": "lease_lost", "termination": None}
            except RecorderFailure:
                try:
                    finalize(r.conn, self.artifacts, r.run_id, fence=r.fence, worker_id=self.worker_id,
                             status="infrastructure_failed", termination="recorder_error", hook=self.hook)
                    return {"status": "infrastructure_failed", "termination": "recorder_error"}
                except Exception:  # noqa: BLE001
                    return {"status": "recorder_failed_unfinalized", "termination": None}
            except Exception as second:  # noqa: BLE001 -- nothing more can be recorded; the lease expires
                return {"status": "worker_error_unrecorded", "termination": None, "error": type(exc).__name__,
                        "secondary_error": type(second).__name__}

    def _check_binding(self, r: _Run) -> None:
        """Before each call: the executing script and gateway are still exactly the bound ones."""
        if self.provider.script_sha256 != r.plan.binding["script_sha256"] \
                or document_digest(r.plan.gateway.model_dump(mode="json")) != r.plan.binding["gateway_config_sha256"]:
            raise ExecutionConfigurationRejected("execution_drift", "the executing configuration changed after claim")

    def _on_late(self, info: dict) -> None:
        self.late_outcomes.append(info)

    def _loop(self, r: _Run, keeper: LeaseKeeper) -> dict[str, Any]:
        st, req, conn = r.st, r.plan.request, r.conn
        lim = req.limits
        row = conn.execute("SELECT session_id, envelope_id FROM reference_runs WHERE id = %s", (r.run_id,)).fetchone()
        r.rec = Recorder(conn, r.run_id, row["session_id"], r.fence, self.worker_id, fault=self.recorder_fault)
        gw = ModelGateway(conn, self.artifacts, self.provider, r.plan.gateway,
                          hook=lambda name, info: self.hook(name, info))
        st.started = time.monotonic()
        st.deadline = st.started + lim.run_watchdog_ms / 1000.0
        reported_out, unparseable = 0, 0
        while True:
            st.phase = "loop"
            if keeper.lost.is_set():
                raise LeaseLost("lease renewal failed")
            if time.monotonic() >= st.deadline:
                return self._at_deadline(r, None, False)
            st.turn += 1
            if st.turn > lim.max_turns:
                return self._stop(r, "task_failed", "turn_limit")
            if reported_out + lim.max_output_tokens_per_call > lim.max_total_output_tokens:
                return self._stop(r, "task_failed", "output_token_limit")
            st.phase = "render"
            prompt = render_prompt(req, st.turn)
            if self.provider.count_tokens(prompt) > lim.max_input_tokens_per_call:
                return self._stop(r, "task_failed", "context_limit")
            st.phase = "store_prompt"
            p_sha = self.artifacts.put(conn, prompt.encode("utf-8"), media_type="text/plain", origin="mock")
            st.phase = "record"
            r.rec.append("model.request", {"turn": st.turn, "template_id": TEMPLATE_ID}, ordinal=str(st.turn),
                         artifact=p_sha)
            st.phase = "call"
            self.hook("worker.before_call", {"turn": st.turn})
            self._check_binding(r)
            ctx = ReferenceCallContext(run_id=r.run_id, turn_ordinal=st.turn, envelope_id=row["envelope_id"],
                                       fence=r.fence, worker_id=self.worker_id, deadline=st.deadline,
                                       late_connect=self.connect, on_late=self._on_late,
                                       guard=lambda c: guard(c, r.run_id, r.fence, self.worker_id))
            try:
                res = gw.call(ctx, TEMPLATE_ID, prompt)
            finally:
                self.late_threads.extend(gw.late_sends)
                gw.late_sends.clear()
            # Precedence: once the deadline has passed, a reply authorizes nothing further -- it is ledger evidence
            # only (already recorded by the gateway), not a recorded agent observation or action.
            if time.monotonic() >= st.deadline:
                return self._at_deadline(r, None, True)
            st.phase = "record"
            call = conn.execute("SELECT reservation_id, input_tokens, output_tokens, response_artifact"
                                " FROM provider_calls WHERE id = %s", (res.provider_call_id,)).fetchone()
            reported_out += call["output_tokens"]
            r.rec.append("model.response", {"turn": st.turn, "provider_call_id": str(res.provider_call_id),
                                            "reservation_id": str(call["reservation_id"]), "reused": res.reused,
                                            "input_tokens": call["input_tokens"],
                                            "output_tokens": call["output_tokens"]},
                         ordinal=str(st.turn), artifact=call["response_artifact"])
            st.phase = "parse"
            self.hook("worker.after_turn", {"turn": st.turn})
            if not _is_continue(res.text.encode("utf-8")):
                unparseable += 1
                if unparseable > self.runner.runner_config.max_unparseable_actions:
                    return self._stop(r, "task_failed", "agent_protocol_error")


def connect_factory(url: str) -> Callable[[], psycopg.Connection]:
    return lambda: db_connect(url)
