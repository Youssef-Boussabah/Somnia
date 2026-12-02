"""Helpers for A2.1 reference-run tests (disposable PostgreSQL only; mock providers only)."""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any

from somnia import budget
from somnia.interfaces import ProviderOutcomeUnknown, ProviderResponse
from somnia.hashing import canonical_json, hash_obj
from somnia.projects import create_project
from somnia.reference import admit, verify_execution
from somnia.reference_profile import FrozenScriptMockProvider, a21_runner, build_request, publish_public_documents
from somnia.wire import model_bytes, sha256_hex


@dataclass
class RefEnv:
    conn: Any
    artifacts: Any
    runner: Any
    project_id: uuid.UUID
    envelope_id: uuid.UUID
    docs: dict


def ref_env(conn, artifacts, *, limit_micro: int = 100_000, parent=None) -> RefEnv:
    runner = a21_runner()
    pid = create_project(conn, f"ref-{uuid.uuid4().hex[:10]}")
    env = budget.create_envelope(conn, pid, f"mock-{uuid.uuid4().hex[:6]}", unit="MOCK_MICRO",
                                 limit_micro=limit_micro, parent_id=parent)
    return RefEnv(conn, artifacts, runner, pid, env, publish_public_documents(conn, artifacts, runner))


def slot() -> str:
    return sha256_hex(uuid.uuid4().bytes)


def new_request(e: RefEnv, **kw):
    return build_request(e.docs, e.runner, run_id=uuid.uuid4(), **kw)


def admit_new(e: RefEnv, *, conn=None, envelope_id=None, slot_commitment=None, **kw):
    req = new_request(e, **kw)
    data = model_bytes(req)
    receipt = admit(conn or e.conn, e.artifacts, e.runner, request_bytes=data, expected_request_sha256=sha256_hex(data),
                    project_id=e.project_id, envelope_id=envelope_id or e.envelope_id,
                    slot_commitment=slot_commitment or slot())
    return receipt, data


def bind(e: RefEnv, run_id, conn=None, provider=None):
    """The verified execution plan a worker binds at claim (A2.1-R01), for tests that claim directly."""
    return verify_execution(conn or e.conn, e.artifacts, run_id, e.runner, provider or e.runner.provider())


class FaultAdapter(FrozenScriptMockProvider):
    """Base of the labelled FAULT-INJECTION test adapters: the frozen-script adapter over an immutable snapshot of
    ``script``, whose ``fault_injection`` label is bound into the run and carried by its manifest."""
    fault_injection = "test-fault"

    def __init__(self, script):
        super().__init__(canonical_json(script).encode("utf-8"), hash_obj(script))


class GatedProvider(FaultAdapter):
    """The FIRST call is accepted and billed at once, but its response reaches the caller only after ``deliver``."""
    fault_injection = "gated-delivery"

    def __init__(self, script, usage: tuple[int, int] | None = None, text: str | None = None):
        super().__init__(script)
        self.computed, self.deliver, self.responses = threading.Event(), threading.Event(), []
        self.usage, self.text = usage, text

    def complete(self, **kw):
        resp = super().complete(**kw)
        if self.text is not None or self.usage is not None:
            resp = ProviderResponse(self.text if self.text is not None else resp.text,
                                    *(self.usage or (resp.input_tokens, resp.output_tokens)), resp.request_id)
        self.responses.append(resp)
        if len(self.responses) == 1:
            self.computed.set()
            assert self.deliver.wait(60)
        return resp


class UnknownOutcomeProvider(FaultAdapter):
    fault_injection = "unknown-outcome"

    def complete(self, **kw):
        self.calls.append(kw["request_key"])
        raise ProviderOutcomeUnknown("mock: connection dropped after send")


class SlowProvider(FaultAdapter):
    fault_injection = "slow-response"

    def __init__(self, script, delay_s: float):
        super().__init__(script)
        self.delay_s = delay_s

    def complete(self, **kw):
        time.sleep(self.delay_s)
        return super().complete(**kw)


def wait_ref_lease_expired(conn, run_id, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = conn.execute("SELECT lease_owner IS NULL OR lease_expires_at <= clock_timestamp() AS expired"
                         " FROM reference_runs WHERE id = %s", (run_id,)).fetchone()
        if r["expired"]:
            return
        time.sleep(0.05)
    raise AssertionError("reference lease did not expire in time")


def counts(conn, run_id) -> dict[str, int]:
    q = lambda sql: conn.execute(sql, (run_id,)).fetchone()["n"]  # noqa: E731
    return {"reservations": q("SELECT count(*) AS n FROM reservations WHERE run_id = %s"),
            "requests": q("SELECT count(*) AS n FROM provider_requests WHERE run_id = %s"),
            "calls": q("SELECT count(*) AS n FROM provider_calls WHERE run_id = %s"),
            "permits": q("SELECT count(*) AS n FROM provider_request_sends s JOIN provider_requests q"
                         " ON q.reservation_id = s.reservation_id WHERE q.run_id = %s"),
            "events": q("SELECT count(*) AS n FROM events e JOIN reference_runs r ON r.session_id = e.session_id"
                        " WHERE r.id = %s")}
