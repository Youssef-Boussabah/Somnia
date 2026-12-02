-- Somnia migration 0004: execution owners (sleep | reference), reference runs and their call attempts, an
-- owner-bound ledger, strengthened request/call/permit guards, and the reference-run lifecycle record (A2.1).
-- Forward-only. Migrations 0001-0003 are unchanged. New SQLSTATEs (somnia/errors.py):
--   SO001 execution ownership / attempt / provenance invariant violation (also: 0004 upgrade preflight refusal)
--   SO002 reference-run lifecycle or event-prefix violation
--
-- Principles (consolidated contract resolution, section 6; DECISIONS D062-D066):
--  * Every gateway reservation, request and call is attributed to a legitimate execution owner: an existing sleep
--    run, or a reference run admitted once under its own identity. No fake sleep runs, snapshots or stage attempts.
--  * The three ledger run_id foreign keys now reference execution_owners. Sleep stage-attempt keys stay as they are.
--    A reference send attempt is a reference_call_attempts row, bound to its reservation (one possible send each).
--  * Historical standalone manual reservations (no owner, no attempt) stay valid. They can never acquire a
--    provider request, permit or call.
--  * The upgrade never repairs accounting history: inconsistent historical relationships abort it with the
--    offending identifiers. D044-D049 billing, request, residual and discrepancy semantics are unchanged.
--  * A2.1-R01 corrections (DECISIONS D071-D076): the verified execution binding is bound to the run at claim and
--    priced reservations must match it; reference session events need an authorized, fenced writer; send permits
--    and discrepancy openings synchronize on the envelope-tree root row; the upgrade preflight covers every
--    historical request/call/permit/residual/discrepancy relationship; sleep subtypes and attempted stages keep
--    their ownership for their lifetime.

SET search_path = somnia, public;

-- ---------------------------------------------------------------- upgrade preflight (before anything is installed)
-- The upgrade refuses (SO001, offending identifiers listed, nothing installed or repaired) any historical row that
-- breaks an owner / reservation / attempt / request / call / permit / residual / discrepancy relationship that the
-- 0003 code itself guaranteed. Legitimate historical exceptions are named explicitly and are NOT refused:
--   * a standalone manual reservation: no owner, no stage attempt, no provider request (never a gateway hold);
--   * a promptless request backfilled by 0003 from pre-0003 data (prompt_artifact NULL); its response can only have
--     been recorded by an operator (operator_recorded_responses, prompt_recorded = false);
--   * a residual hold of a reconciled, still-outstanding request (remaining possible charge kept held);
--   * an open or resolved billing discrepancy that matches its reservation and recorded response;
--   * a response recorded after an abandonment (the late response is kept; D046/D048);
--   * an open send permit of an outstanding request (its sender's state is unknown; D046).
-- (A2.1-R01 / A21-R08: the request key, mock flag, prompt, permit, residual, discrepancy, abandonment and operator
-- record relationships were added to the owner/envelope/attempt checks of the original A2.1 preflight.)
DO $$
DECLARE ids text;
BEGIN
  SELECT string_agg(r.id::text, ', ' ORDER BY r.id) INTO ids FROM somnia.sleep_runs r
    JOIN somnia.snapshots s ON s.id = r.snapshot_id JOIN somnia.budget_envelopes e ON e.id = r.envelope_id
   WHERE s.project_id <> r.project_id OR e.project_id <> r.project_id;
  IF ids IS NOT NULL THEN
    RAISE EXCEPTION 'cannot apply 0004: sleep run(s) whose snapshot or envelope belong to another project: %', ids
      USING ERRCODE = 'SO001';
  END IF;
  SELECT string_agg(x.id::text, ', ' ORDER BY x.id) INTO ids FROM somnia.reservations x
    JOIN somnia.sleep_runs r ON r.id = x.run_id WHERE x.envelope_id <> r.envelope_id;
  IF ids IS NOT NULL THEN
    RAISE EXCEPTION 'cannot apply 0004: owned reservation(s) on an envelope other than their run''s: %', ids
      USING ERRCODE = 'SO001';
  END IF;
  SELECT string_agg(x.id::text, ', ' ORDER BY x.id) INTO ids FROM somnia.reservations x
   WHERE x.stage_attempt_id IS NOT NULL AND (x.run_id IS NULL OR NOT EXISTS (
         SELECT 1 FROM somnia.stage_attempts a WHERE a.id = x.stage_attempt_id AND a.run_id = x.run_id));
  IF ids IS NOT NULL THEN
    RAISE EXCEPTION 'cannot apply 0004: reservation(s) whose stage attempt belongs to no run or another run: %', ids
      USING ERRCODE = 'SO001';
  END IF;
  -- Every gateway request (pre-0004 requests all came from the sleep gateway) is owned, names its own stage attempt,
  -- carries exactly its reservation's key <request_key>:<stage_attempt_id>, provider and model, and a mock flag that
  -- matches the envelope's unit.
  SELECT string_agg(q.reservation_id::text, ', ' ORDER BY q.reservation_id) INTO ids FROM somnia.provider_requests q
    JOIN somnia.reservations x ON x.id = q.reservation_id JOIN somnia.budget_envelopes e ON e.id = x.envelope_id
   WHERE q.run_id IS NULL OR q.run_id IS DISTINCT FROM x.run_id OR q.stage_attempt_id IS DISTINCT FROM x.stage_attempt_id
      OR x.stage_attempt_id IS NULL OR q.provider <> x.provider OR q.model <> x.model
      OR x.idempotency_key IS DISTINCT FROM q.request_key || ':' || x.stage_attempt_id::text
      OR q.is_mock <> (e.unit = 'MOCK_MICRO');
  IF ids IS NOT NULL THEN
    RAISE EXCEPTION 'cannot apply 0004: provider request(s) without an owner or disagreeing with their reservation: %',
      ids USING ERRCODE = 'SO001';
  END IF;
  -- Every call has its request and carries exactly that request's identity and prompt; a promptless call exists only
  -- as an operator-recorded response (the legitimate pre-0003 exception), and an operator record matches its call.
  SELECT string_agg(c.id::text, ', ' ORDER BY c.id) INTO ids FROM somnia.provider_calls c
    LEFT JOIN somnia.provider_requests q ON q.reservation_id = c.reservation_id
    LEFT JOIN somnia.operator_recorded_responses o ON o.provider_call_id = c.id
   WHERE q.reservation_id IS NULL OR c.run_id IS NULL OR c.run_id IS DISTINCT FROM q.run_id
      OR c.stage_attempt_id IS DISTINCT FROM q.stage_attempt_id
      OR c.request_key <> q.request_key OR c.provider <> q.provider OR c.model <> q.model OR c.is_mock <> q.is_mock
      OR c.prompt_artifact IS DISTINCT FROM q.prompt_artifact
      OR (c.prompt_artifact IS NULL AND o.provider_call_id IS NULL)
      OR (o.provider_call_id IS NOT NULL AND (o.reservation_id <> c.reservation_id
                                              OR o.prompt_recorded <> (c.prompt_artifact IS NOT NULL)));
  IF ids IS NOT NULL THEN
    RAISE EXCEPTION 'cannot apply 0004: provider call(s) without an owner or disagreeing with their request: %', ids
      USING ERRCODE = 'SO001';
  END IF;
  -- A send permit is still open only while its request is outstanding: no response and a hold not released.
  SELECT string_agg(s.reservation_id::text, ', ' ORDER BY s.reservation_id) INTO ids FROM somnia.provider_request_sends s
    JOIN somnia.reservations x ON x.id = s.reservation_id
   WHERE s.ended_at IS NULL AND (x.state = 'released'
         OR EXISTS (SELECT 1 FROM somnia.provider_calls c WHERE c.reservation_id = s.reservation_id));
  IF ids IS NOT NULL THEN
    RAISE EXCEPTION 'cannot apply 0004: open send permit(s) of a completed or released request: %', ids
      USING ERRCODE = 'SO001';
  END IF;
  -- An abandonment resolves only a request whose hold left 'reserved' without being released (0003 rule).
  SELECT string_agg(a.reservation_id::text, ', ' ORDER BY a.reservation_id) INTO ids
    FROM somnia.provider_request_abandonments a JOIN somnia.reservations x ON x.id = a.reservation_id
   WHERE x.state IN ('reserved', 'released');
  IF ids IS NOT NULL THEN
    RAISE EXCEPTION 'cannot apply 0004: abandonment(s) of a hold that is reserved or released: %', ids
      USING ERRCODE = 'SO001';
  END IF;
  -- A residual hold is the remaining possible charge (bound - reconciled amount) of a settled request, on the hold's
  -- own envelope; it is still open only while the request has neither a response nor an abandonment.
  SELECT string_agg(h.reservation_id::text, ', ' ORDER BY h.reservation_id) INTO ids FROM somnia.request_residual_holds h
    JOIN somnia.reservations x ON x.id = h.reservation_id
   WHERE h.envelope_id <> x.envelope_id OR x.state <> 'settled' OR h.amount_micro <> x.amount_micro - x.actual_micro
      OR (h.released_at IS NULL AND (
            EXISTS (SELECT 1 FROM somnia.provider_calls c WHERE c.reservation_id = h.reservation_id)
         OR EXISTS (SELECT 1 FROM somnia.provider_request_abandonments a WHERE a.reservation_id = h.reservation_id)));
  IF ids IS NOT NULL THEN
    RAISE EXCEPTION 'cannot apply 0004: residual hold(s) disagreeing with their reservation or request: %', ids
      USING ERRCODE = 'SO001';
  END IF;
  -- A billing discrepancy matches its reservation (envelope, root, final state, operator amount) and the response
  -- recorded for that same reservation.
  SELECT string_agg(d.id::text, ', ' ORDER BY d.id) INTO ids FROM somnia.billing_discrepancies d
    JOIN somnia.reservations x ON x.id = d.reservation_id
    LEFT JOIN somnia.provider_calls c ON c.id = d.provider_call_id
   WHERE d.envelope_id <> x.envelope_id OR d.root_envelope_id IS DISTINCT FROM somnia.envelope_root(d.envelope_id)
      OR x.state NOT IN ('settled', 'released') OR d.operator_micro <> COALESCE(x.actual_micro, 0)
      OR c.id IS NULL OR c.reservation_id <> d.reservation_id;
  IF ids IS NOT NULL THEN
    RAISE EXCEPTION 'cannot apply 0004: billing discrepanc(ies) disagreeing with their reservation or response: %', ids
      USING ERRCODE = 'SO001';
  END IF;
END $$;

-- ---------------------------------------------------------------- execution owners
ALTER TABLE budget_envelopes ADD CONSTRAINT budget_envelopes_id_project UNIQUE (id, project_id);

CREATE TABLE execution_owners (
  id           uuid PRIMARY KEY,
  kind         text NOT NULL CHECK (kind IN ('sleep', 'reference')),
  project_id   uuid NOT NULL REFERENCES projects(id),
  envelope_id  uuid NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT clock_timestamp(),
  UNIQUE (id, kind),
  UNIQUE (id, project_id, envelope_id),
  FOREIGN KEY (envelope_id, project_id) REFERENCES budget_envelopes (id, project_id)
);
SELECT make_immutable('execution_owners');

-- Existing sleep runs keep their ids and become owners (validated by the preflight above).
INSERT INTO execution_owners (id, kind, project_id, envelope_id, created_at)
SELECT id, 'sleep', project_id, envelope_id, created_at FROM sleep_runs;

ALTER TABLE sleep_runs ADD COLUMN owner_kind text NOT NULL DEFAULT 'sleep' CHECK (owner_kind = 'sleep');
ALTER TABLE sleep_runs ADD CONSTRAINT sleep_runs_owner FOREIGN KEY (id, project_id, envelope_id)
  REFERENCES execution_owners (id, project_id, envelope_id) DEFERRABLE INITIALLY DEFERRED;
ALTER TABLE sleep_runs ADD CONSTRAINT sleep_runs_owner_kind FOREIGN KEY (id, owner_kind)
  REFERENCES execution_owners (id, kind) DEFERRABLE INITIALLY DEFERRED;

-- A sleep run registers its owner only when a row is actually inserted (ON CONFLICT DO NOTHING inserts nothing,
-- so it registers nothing). The deferred foreign keys above check the pairing at commit.
CREATE FUNCTION sleep_run_register_owner() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO somnia.execution_owners (id, kind, project_id, envelope_id)
       VALUES (NEW.id, 'sleep', NEW.project_id, NEW.envelope_id);
  RETURN NULL;
END $$;
CREATE TRIGGER sleep_run_owner AFTER INSERT ON sleep_runs
  FOR EACH ROW EXECUTE FUNCTION sleep_run_register_owner();

-- Lifetime subtype integrity (A2.1-R01 / A21-R09). An owner row is immutable and permanent, so its sleep subtype is
-- too: a sleep run is never deleted (nothing in Somnia deletes one; history is retained). Its owner identity columns
-- (id, project, envelope, kind) are held to the owner by the deferred foreign keys above on every update.
CREATE TRIGGER sleep_run_no_delete BEFORE DELETE OR TRUNCATE ON sleep_runs
  FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation();

-- A stage attempt named by a ledger row stays an attempt of that row's run for the lifetime of both: the ledger's
-- (stage_attempt_id, run_id) pairs reference stage_attempts (id, run_id), so reassigning an attempted stage to
-- another run is refused by ordinary foreign-key checking. (Validated against existing rows by the preflight.)
ALTER TABLE stage_attempts ADD CONSTRAINT stage_attempts_id_run UNIQUE (id, run_id);

-- ---------------------------------------------------------------- reference runs (A2.1: development, mock, non-resumable)
CREATE TABLE reference_runs (
  id                  uuid PRIMARY KEY,
  owner_kind          text NOT NULL DEFAULT 'reference' CHECK (owner_kind = 'reference'),
  project_id          uuid NOT NULL,
  envelope_id         uuid NOT NULL,
  session_id          uuid NOT NULL UNIQUE REFERENCES sessions(id),
  request_sha256      text NOT NULL CHECK (request_sha256 ~ '^[0-9a-f]{64}$'),
  request_artifact    text NOT NULL REFERENCES artifacts(sha256),
  slot_commitment     text NOT NULL UNIQUE CHECK (slot_commitment ~ '^[0-9a-f]{64}$'),
  attempt_no          integer NOT NULL CHECK (attempt_no = 1),   -- A2.1: no cross-attempt technical retry
  partition           text NOT NULL CHECK (partition = 'development'),
  observation_kind    text NOT NULL CHECK (observation_kind = 'mock_model_development'),
  status              text NOT NULL CHECK (status IN ('admitted', 'running', 'blocked', 'finalizing',
                                                      'completed', 'task_failed', 'infrastructure_failed')),
  fence               bigint NOT NULL DEFAULT 0 CHECK (fence >= 0),
  lease_owner         text,
  lease_expires_at    timestamptz,
  blocked_reason      text CHECK (blocked_reason IN ('uncertain_billing', 'request_outstanding',
                                                     'operator_recorded_response', 'billing_discrepancy')),
  runtime_provenance  jsonb,              -- code provenance captured by the executing runner at claim (write-once)
  -- The executing configuration, verified against the admitted request by the runner before claim and bound here
  -- at claim (write-once; A2.1-R01): runner/tool/capability/gateway digests, the full gateway pricing, the model
  -- binding, the immutable mock script digest and the provider adapter (frozen script or labelled fault injection).
  -- Reference reservations must match it (reservation_owner_check); the verifier reconciles manifests with it.
  execution_binding   jsonb,
  execution_binding_sha256 text CHECK (execution_binding_sha256 ~ '^[0-9a-f]{64}$'),
  -- finalization intent (write-once; the frozen pre-terminal prefix 1..prefix_length)
  final_status        text CHECK (final_status IN ('completed', 'task_failed', 'infrastructure_failed')),
  final_termination   text,
  prefix_length       integer CHECK (prefix_length >= 1),
  prefix_head         text CHECK (prefix_head ~ '^[0-9a-f]{64}$'),
  ended_at            timestamptz,
  close_actor         text,
  close_reason        text,
  -- terminal commitment (write-once; the owner row is the authority for the committed terminal head)
  result_artifact     text REFERENCES artifacts(sha256),
  manifest_artifact   text REFERENCES artifacts(sha256),
  terminal_event_id   uuid REFERENCES events(id),
  terminal_event_hash text,
  final_event_count   integer,
  admitted_at         timestamptz NOT NULL DEFAULT clock_timestamp(),
  started_at          timestamptz,
  finished_at         timestamptz,
  CHECK ((lease_owner IS NULL) = (lease_expires_at IS NULL)),
  CHECK ((execution_binding IS NULL) = (execution_binding_sha256 IS NULL)),
  CHECK (status = 'admitted' OR (execution_binding IS NOT NULL AND runtime_provenance IS NOT NULL)),
  CHECK (execution_binding IS NULL OR jsonb_typeof(execution_binding -> 'gateway_config') = 'object'),
  CHECK ((status = 'blocked') = (blocked_reason IS NOT NULL)),
  CHECK ((status IN ('finalizing', 'completed', 'task_failed', 'infrastructure_failed')) = (final_status IS NOT NULL)),
  CHECK ((final_status IS NULL) = (final_termination IS NULL) AND (final_status IS NULL) = (prefix_length IS NULL)
         AND (final_status IS NULL) = (prefix_head IS NULL) AND (final_status IS NULL) = (ended_at IS NULL)),
  CHECK ((close_actor IS NULL) = (close_reason IS NULL)
         AND (close_actor IS NOT NULL) = (final_termination IS NOT DISTINCT FROM 'operator_closed_while_blocked')),
  CHECK (final_status IS NULL
         OR (final_status = 'completed' AND final_termination = 'submitted')
         OR (final_status = 'task_failed' AND final_termination IN ('no_submission', 'malformed_submission',
             'agent_protocol_error', 'forbidden_tool_request', 'turn_limit', 'tool_limit', 'context_limit',
             'output_token_limit', 'sandbox_time_limit'))
         OR (final_status = 'infrastructure_failed' AND final_termination IN ('provider_not_sent', 'provider_error',
             'sandbox_error', 'supervisor_error', 'recorder_error', 'budget_unavailable', 'run_watchdog',
             'lease_lost', 'operator_closed_while_blocked'))),
  CHECK ((status IN ('completed', 'task_failed', 'infrastructure_failed')) = (result_artifact IS NOT NULL)),
  CHECK ((result_artifact IS NULL) = (manifest_artifact IS NULL) AND (result_artifact IS NULL) = (terminal_event_id IS NULL)
         AND (result_artifact IS NULL) = (terminal_event_hash IS NULL)
         AND (result_artifact IS NULL) = (final_event_count IS NULL) AND (result_artifact IS NULL) = (finished_at IS NULL)),
  CHECK (status NOT IN ('completed', 'task_failed', 'infrastructure_failed')
         OR (status = final_status AND lease_owner IS NULL AND final_event_count = prefix_length + 1)),
  CHECK (status <> 'running' OR lease_owner IS NOT NULL),
  FOREIGN KEY (id, owner_kind) REFERENCES execution_owners (id, kind) DEFERRABLE INITIALLY DEFERRED,
  FOREIGN KEY (id, project_id, envelope_id) REFERENCES execution_owners (id, project_id, envelope_id)
    DEFERRABLE INITIALLY DEFERRED
);
CREATE TRIGGER reference_run_no_delete BEFORE DELETE OR TRUNCATE ON reference_runs
  FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation();

CREATE FUNCTION reference_run_insert_check() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE s record; u text;
BEGIN
  IF NEW.status <> 'admitted' OR NEW.fence <> 0 OR NEW.lease_owner IS NOT NULL OR NEW.runtime_provenance IS NOT NULL
     OR NEW.execution_binding IS NOT NULL OR NEW.started_at IS NOT NULL THEN
    RAISE EXCEPTION 'a reference run is admitted unclaimed' USING ERRCODE = 'SO002';
  END IF;
  SELECT project_id, partition, origin, purpose INTO s FROM somnia.sessions WHERE id = NEW.session_id;
  IF s.project_id IS DISTINCT FROM NEW.project_id OR s.partition <> 'development' OR s.origin <> 'mock'
     OR s.purpose <> 'experience' THEN
    RAISE EXCEPTION 'reference run % needs its own development/mock/experience session in its project', NEW.id
      USING ERRCODE = 'SO001';
  END IF;
  IF EXISTS (SELECT 1 FROM somnia.events WHERE session_id = NEW.session_id) THEN
    RAISE EXCEPTION 'reference run session must start empty' USING ERRCODE = 'SO001';
  END IF;
  SELECT unit INTO u FROM somnia.budget_envelopes WHERE id = NEW.envelope_id AND project_id = NEW.project_id;
  IF u IS DISTINCT FROM 'MOCK_MICRO' THEN
    RAISE EXCEPTION 'A2 reference runs use only MOCK_MICRO envelopes of their own project' USING ERRCODE = 'SO001';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER reference_run_insert BEFORE INSERT ON reference_runs
  FOR EACH ROW EXECUTE FUNCTION reference_run_insert_check();

CREATE FUNCTION reference_run_update_check() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE terminal text[] := ARRAY['completed', 'task_failed', 'infrastructure_failed']; ev record; n int;
BEGIN
  IF OLD.status = ANY (terminal) THEN
    RAISE EXCEPTION 'reference run % is terminal and immutable', OLD.id USING ERRCODE = 'SO002';
  END IF;
  IF (NEW.id, NEW.owner_kind, NEW.project_id, NEW.envelope_id, NEW.session_id, NEW.request_sha256, NEW.request_artifact,
      NEW.slot_commitment, NEW.attempt_no, NEW.partition, NEW.observation_kind, NEW.admitted_at)
     IS DISTINCT FROM
     (OLD.id, OLD.owner_kind, OLD.project_id, OLD.envelope_id, OLD.session_id, OLD.request_sha256, OLD.request_artifact,
      OLD.slot_commitment, OLD.attempt_no, OLD.partition, OLD.observation_kind, OLD.admitted_at) THEN
    RAISE EXCEPTION 'reference run identity and admitted request are immutable' USING ERRCODE = 'SO002';
  END IF;
  IF NEW.fence < OLD.fence THEN
    RAISE EXCEPTION 'reference run fence may not decrease' USING ERRCODE = 'SO002';
  END IF;
  IF (OLD.runtime_provenance IS NOT NULL AND NEW.runtime_provenance IS DISTINCT FROM OLD.runtime_provenance)
     OR (OLD.execution_binding IS NOT NULL AND (NEW.execution_binding, NEW.execution_binding_sha256)
         IS DISTINCT FROM (OLD.execution_binding, OLD.execution_binding_sha256))
     OR (OLD.started_at IS NOT NULL AND NEW.started_at IS DISTINCT FROM OLD.started_at) THEN
    RAISE EXCEPTION 'runtime provenance, execution binding and start time are write-once' USING ERRCODE = 'SO002';
  END IF;
  IF OLD.status = 'admitted' AND NEW.execution_binding IS NULL THEN
    RAISE EXCEPTION 'a reference run is claimed only with its verified execution binding' USING ERRCODE = 'SO002';
  END IF;
  IF OLD.final_status IS NOT NULL AND (NEW.final_status, NEW.final_termination, NEW.prefix_length, NEW.prefix_head,
       NEW.ended_at, NEW.close_actor, NEW.close_reason) IS DISTINCT FROM (OLD.final_status, OLD.final_termination,
       OLD.prefix_length, OLD.prefix_head, OLD.ended_at, OLD.close_actor, OLD.close_reason) THEN
    RAISE EXCEPTION 'a recorded finalization intent is immutable' USING ERRCODE = 'SO002';
  END IF;
  -- A lease changes hands only with a new fence, and only after the previous lease expired (no lease stealing).
  IF NEW.fence > OLD.fence AND OLD.lease_owner IS NOT NULL AND OLD.lease_expires_at > clock_timestamp() THEN
    RAISE EXCEPTION 'reference run % is leased until %; it cannot be taken over', OLD.id, OLD.lease_expires_at
      USING ERRCODE = 'SO002';
  END IF;
  IF NEW.lease_owner IS DISTINCT FROM OLD.lease_owner AND NEW.lease_owner IS NOT NULL AND NEW.fence = OLD.fence THEN
    RAISE EXCEPTION 'a new lease owner needs a new fence' USING ERRCODE = 'SO002';
  END IF;
  IF NOT ((OLD.status = 'admitted' AND NEW.status = 'running' AND NEW.fence > OLD.fence)
          OR (OLD.status = 'running' AND NEW.status IN ('running', 'blocked', 'finalizing'))
          OR (OLD.status = 'blocked' AND NEW.status = 'finalizing' AND NEW.fence > OLD.fence)
          OR (OLD.status = 'finalizing' AND NEW.status = 'finalizing')
          OR (OLD.status = 'finalizing' AND NEW.status = OLD.final_status)) THEN
    RAISE EXCEPTION 'invalid reference run transition % -> %', OLD.status, NEW.status USING ERRCODE = 'SO002';
  END IF;
  -- Entering finalization: the intent must name the current, complete, sealed session prefix.
  IF NEW.status = 'finalizing' AND OLD.status <> 'finalizing' THEN
    IF (OLD.status = 'blocked') <> (NEW.final_termination = 'operator_closed_while_blocked') THEN
      RAISE EXCEPTION 'only an operator close finalizes a blocked run, and only a blocked run is closed'
        USING ERRCODE = 'SO002';
    END IF;
    IF OLD.status = 'running' AND (NEW.fence <> OLD.fence OR OLD.lease_expires_at <= clock_timestamp()) THEN
      RAISE EXCEPTION 'finalization intent needs the live lease' USING ERRCODE = 'SO002';
    END IF;
    SELECT count(*) INTO n FROM somnia.events WHERE session_id = NEW.session_id;
    SELECT seq, event_hash INTO ev FROM somnia.events WHERE session_id = NEW.session_id ORDER BY seq DESC LIMIT 1;
    IF n <> NEW.prefix_length OR ev.seq <> NEW.prefix_length OR ev.event_hash <> NEW.prefix_head THEN
      RAISE EXCEPTION 'finalization intent does not name the current session prefix' USING ERRCODE = 'SO002';
    END IF;
  END IF;
  -- Terminal commit: exactly one terminal event N+1 extending the frozen prefix, bound to the result, by the
  -- live lease holder; nothing after it.
  IF NEW.status = ANY (terminal) THEN
    IF OLD.lease_owner IS NULL OR OLD.lease_expires_at <= clock_timestamp() OR NEW.fence <> OLD.fence THEN
      RAISE EXCEPTION 'terminal commit needs the live finalization lease' USING ERRCODE = 'SO002';
    END IF;
    SELECT id, seq, event_type, prev_hash, event_hash, artifact_sha256 INTO ev FROM somnia.events
     WHERE id = NEW.terminal_event_id AND session_id = NEW.session_id;
    SELECT count(*) INTO n FROM somnia.events WHERE session_id = NEW.session_id;
    IF ev.id IS NULL OR ev.seq <> NEW.prefix_length + 1 OR ev.event_type <> 'run.terminated'
       OR ev.prev_hash IS DISTINCT FROM NEW.prefix_head OR ev.event_hash <> NEW.terminal_event_hash
       OR ev.artifact_sha256 IS DISTINCT FROM NEW.result_artifact OR n <> NEW.prefix_length + 1 THEN
      RAISE EXCEPTION 'terminal commitment does not match the sealed prefix and its single terminal event'
        USING ERRCODE = 'SO002';
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER reference_run_update BEFORE UPDATE ON reference_runs
  FOR EACH ROW EXECUTE FUNCTION reference_run_update_check();

-- Events of a reference run's session follow its lifecycle: admission event first; no action events once the
-- prefix is frozen; exactly one terminal event N+1; nothing after the terminal commit.
--
-- Attribution (A2.1-R01 / A21-R04): every event of a reference session is appended only through an authorized
-- writer declared in the SAME transaction with the transaction-local setting
--   somnia.reference_event_writer = '<run id>|<role>|<fence>|<worker>'
-- and each role may append only its own event types:
--   admission      run.admitted (seq 1, unclaimed run)
--   worker         run.started, model.request, model.response, run.stopped, run.deadline_exceeded,
--                  run.worker_error, run.blocked -- by the live lease holder at its own fence, status running
--   recovery       run.recovered, run.blocked -- by the live lease holder that took over, status running
--   operator_close run.closed -- blocked run only
--   finalization   run.terminated -- live finalization lease holder, seq N+1 of the frozen prefix
-- Worker and recovery events also carry their fence and worker in the payload, so attribution is part of the
-- hash-chained evidence and is checked against the lease at insertion. The generic event API (no writer declared)
-- cannot append to a reference session. The classification read takes no lock; authorized callers already hold the
-- owner row (owner before session), so the FOR SHARE below never inverts the lock order of an authorized path.
CREATE FUNCTION reference_event_check() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r record; w text[]; rid uuid; role text; wfence bigint; worker text;
BEGIN
  SELECT id, status, prefix_length INTO r FROM somnia.reference_runs WHERE session_id = NEW.session_id;
  IF NOT FOUND THEN
    RETURN NEW;
  END IF;
  rid := r.id;
  -- Lifecycle-state rules first (unlocked preview; repeated below under the owner lock), then the writer.
  IF r.status IN ('completed', 'task_failed', 'infrastructure_failed') THEN
    RAISE EXCEPTION 'reference run session is sealed' USING ERRCODE = 'SO002';
  ELSIF r.status = 'admitted' AND NOT (NEW.seq = 1 AND NEW.event_type = 'run.admitted') THEN
    RAISE EXCEPTION 'an admitted reference run records only its admission event' USING ERRCODE = 'SO002';
  ELSIF r.status = 'finalizing' AND NOT (NEW.event_type = 'run.terminated' AND NEW.seq = r.prefix_length + 1) THEN
    RAISE EXCEPTION 'reference run prefix is frozen for finalization' USING ERRCODE = 'SO002';
  ELSIF r.status = 'blocked' AND NEW.event_type <> 'run.closed' THEN
    RAISE EXCEPTION 'a blocked reference run records only an operator close' USING ERRCODE = 'SO002';
  ELSIF r.status = 'running' AND NEW.event_type IN ('run.admitted', 'run.closed', 'run.terminated') THEN
    RAISE EXCEPTION 'event type % is not allowed while running', NEW.event_type USING ERRCODE = 'SO002';
  END IF;
  w := string_to_array(coalesce(current_setting('somnia.reference_event_writer', true), ''), '|');
  IF coalesce(array_length(w, 1), 0) <> 4 OR w[1] IS DISTINCT FROM rid::text OR w[3] !~ '^[0-9]+$' THEN
    RAISE EXCEPTION 'events of reference run % are appended only through its authorized, fenced writer', rid
      USING ERRCODE = 'SO002';
  END IF;
  role := w[2];
  wfence := w[3]::bigint;
  worker := w[4];
  SELECT status, prefix_length, fence, lease_owner, lease_expires_at > clock_timestamp() AS live INTO r
    FROM somnia.reference_runs WHERE id = rid FOR SHARE;
  IF role = 'admission' THEN
    IF NOT (r.status = 'admitted' AND NEW.seq = 1 AND NEW.event_type = 'run.admitted') THEN
      RAISE EXCEPTION 'the admission writer records only the admission event' USING ERRCODE = 'SO002';
    END IF;
  ELSIF role IN ('worker', 'recovery', 'finalization') THEN
    IF r.fence IS DISTINCT FROM wfence OR r.lease_owner IS DISTINCT FROM worker OR NOT coalesce(r.live, false) THEN
      RAISE EXCEPTION 'stale or unauthorized writer % (fence %) for reference run %', worker, wfence, rid
        USING ERRCODE = 'SO002';
    END IF;
    IF (role = 'worker' AND NOT (r.status = 'running' AND NEW.event_type IN ('run.started', 'model.request',
          'model.response', 'run.stopped', 'run.deadline_exceeded', 'run.worker_error', 'run.blocked')))
       OR (role = 'recovery' AND NOT (r.status = 'running' AND NEW.event_type IN ('run.recovered', 'run.blocked')))
       OR (role = 'finalization' AND NOT (r.status = 'finalizing' AND NEW.event_type = 'run.terminated')) THEN
      RAISE EXCEPTION 'writer role % may not append % while the run is %', role, NEW.event_type, r.status
        USING ERRCODE = 'SO002';
    END IF;
    IF role IN ('worker', 'recovery') AND ((NEW.payload ->> 'fence') IS DISTINCT FROM wfence::text
                                           OR (NEW.payload ->> 'worker') IS DISTINCT FROM worker) THEN
      RAISE EXCEPTION 'reference action events carry their writer''s fence and worker' USING ERRCODE = 'SO002';
    END IF;
  ELSIF role = 'operator_close' THEN
    IF NOT (r.status = 'blocked' AND NEW.event_type = 'run.closed') THEN
      RAISE EXCEPTION 'the operator-close writer records only the close of a blocked run' USING ERRCODE = 'SO002';
    END IF;
  ELSE
    RAISE EXCEPTION 'unknown reference event writer role %', role USING ERRCODE = 'SO002';
  END IF;
  IF r.status IN ('completed', 'task_failed', 'infrastructure_failed') THEN
    RAISE EXCEPTION 'reference run session is sealed' USING ERRCODE = 'SO002';
  ELSIF r.status = 'admitted' AND NOT (NEW.seq = 1 AND NEW.event_type = 'run.admitted') THEN
    RAISE EXCEPTION 'an admitted reference run records only its admission event' USING ERRCODE = 'SO002';
  ELSIF r.status = 'finalizing' AND NOT (NEW.event_type = 'run.terminated' AND NEW.seq = r.prefix_length + 1) THEN
    RAISE EXCEPTION 'reference run prefix is frozen for finalization' USING ERRCODE = 'SO002';
  ELSIF r.status = 'blocked' AND NEW.event_type <> 'run.closed' THEN
    RAISE EXCEPTION 'a blocked reference run records only an operator close' USING ERRCODE = 'SO002';
  ELSIF r.status = 'running' AND NEW.event_type IN ('run.admitted', 'run.closed', 'run.terminated') THEN
    RAISE EXCEPTION 'event type % is not allowed while running', NEW.event_type USING ERRCODE = 'SO002';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER reference_event_guard BEFORE INSERT ON events
  FOR EACH ROW EXECUTE FUNCTION reference_event_check();

-- Every owner has exactly one subtype row of its own kind (checked at commit; no orphan owner can persist).
CREATE FUNCTION owner_subtype_check() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (NEW.kind = 'sleep' AND NOT EXISTS (SELECT 1 FROM somnia.sleep_runs WHERE id = NEW.id))
     OR (NEW.kind = 'reference' AND NOT EXISTS (SELECT 1 FROM somnia.reference_runs WHERE id = NEW.id)) THEN
    RAISE EXCEPTION 'execution owner % (%) has no subtype row of its kind', NEW.id, NEW.kind USING ERRCODE = 'SO001';
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER owner_subtype_exists AFTER INSERT ON execution_owners DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION owner_subtype_check();

-- ---------------------------------------------------------------- reference call attempts (one possible send each)
CREATE TABLE reference_call_attempts (
  id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id               uuid NOT NULL REFERENCES reference_runs(id),
  turn_ordinal         integer NOT NULL CHECK (turn_ordinal >= 1),
  fence                bigint NOT NULL,
  worker_id            text NOT NULL,
  logical_request_key  text NOT NULL CHECK (logical_request_key ~ '^[0-9a-f]{64}$'),
  created_at           timestamptz NOT NULL DEFAULT clock_timestamp(),
  UNIQUE (run_id, turn_ordinal),   -- A2: at most one attempted call per turn, no in-run resend
  UNIQUE (id, run_id)
);
SELECT make_immutable('reference_call_attempts');

CREATE FUNCTION reference_call_attempt_check() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r record;
BEGIN
  SELECT status, fence, lease_owner, lease_expires_at > clock_timestamp() AS live INTO r
    FROM somnia.reference_runs WHERE id = NEW.run_id FOR SHARE;
  IF NOT FOUND OR r.status <> 'running' OR NOT r.live OR r.fence <> NEW.fence OR r.lease_owner <> NEW.worker_id THEN
    RAISE EXCEPTION 'stale or unauthorized worker % (fence %) cannot attempt a call for reference run %',
      NEW.worker_id, NEW.fence, NEW.run_id USING ERRCODE = 'SO001';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER reference_call_attempt_guard BEFORE INSERT ON reference_call_attempts
  FOR EACH ROW EXECUTE FUNCTION reference_call_attempt_check();

-- ---------------------------------------------------------------- owner-bound ledger
ALTER TABLE reservations DROP CONSTRAINT reservations_run_id_fkey;
ALTER TABLE reservations ADD CONSTRAINT reservations_owner_fkey FOREIGN KEY (run_id) REFERENCES execution_owners(id);
ALTER TABLE reservations ADD COLUMN reference_call_attempt_id uuid UNIQUE;
ALTER TABLE reservations ADD CONSTRAINT reservations_reference_attempt_fkey
  FOREIGN KEY (reference_call_attempt_id, run_id) REFERENCES reference_call_attempts (id, run_id);
ALTER TABLE reservations ADD CONSTRAINT reservations_one_attempt_kind
  CHECK (stage_attempt_id IS NULL OR reference_call_attempt_id IS NULL);
ALTER TABLE reservations ADD CONSTRAINT reservations_attempt_needs_owner
  CHECK (run_id IS NOT NULL OR (stage_attempt_id IS NULL AND reference_call_attempt_id IS NULL));
ALTER TABLE reservations ADD CONSTRAINT reservations_stage_attempt_of_owner
  FOREIGN KEY (stage_attempt_id, run_id) REFERENCES stage_attempts (id, run_id);
ALTER TABLE provider_requests ADD CONSTRAINT provider_requests_stage_attempt_of_owner
  FOREIGN KEY (stage_attempt_id, run_id) REFERENCES stage_attempts (id, run_id);
ALTER TABLE provider_calls ADD CONSTRAINT provider_calls_stage_attempt_of_owner
  FOREIGN KEY (stage_attempt_id, run_id) REFERENCES stage_attempts (id, run_id);

ALTER TABLE provider_requests DROP CONSTRAINT provider_requests_run_id_fkey;
ALTER TABLE provider_requests ADD CONSTRAINT provider_requests_owner_fkey FOREIGN KEY (run_id) REFERENCES execution_owners(id);
ALTER TABLE provider_requests ALTER COLUMN run_id SET NOT NULL;
ALTER TABLE provider_calls DROP CONSTRAINT provider_calls_run_id_fkey;
ALTER TABLE provider_calls ADD CONSTRAINT provider_calls_owner_fkey FOREIGN KEY (run_id) REFERENCES execution_owners(id);
ALTER TABLE provider_calls ALTER COLUMN run_id SET NOT NULL;

-- A reservation with an owner is on the owner's envelope, with the attempt shape of the owner's kind. A reference
-- reservation is made only by the live lease holder of a running reference run, for its own call attempt.
CREATE FUNCTION reservation_owner_check() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE o record; r record;
BEGIN
  IF NEW.run_id IS NULL THEN
    RETURN NEW;  -- standalone manual hold: it can never acquire a provider request, permit or call
  END IF;
  SELECT kind, envelope_id INTO o FROM somnia.execution_owners WHERE id = NEW.run_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'reservation owner % is not an execution owner', NEW.run_id USING ERRCODE = 'SO001';
  END IF;
  IF NEW.envelope_id <> o.envelope_id THEN
    RAISE EXCEPTION 'reservation envelope % is not its owner''s envelope %', NEW.envelope_id, o.envelope_id
      USING ERRCODE = 'SO001';
  END IF;
  IF o.kind = 'sleep' THEN
    IF NEW.reference_call_attempt_id IS NOT NULL OR (NEW.stage_attempt_id IS NOT NULL AND NOT EXISTS (
         SELECT 1 FROM somnia.stage_attempts a WHERE a.id = NEW.stage_attempt_id AND a.run_id = NEW.run_id)) THEN
      RAISE EXCEPTION 'a sleep reservation may only name a stage attempt of its own run' USING ERRCODE = 'SO001';
    END IF;
  ELSE
    IF NEW.stage_attempt_id IS NOT NULL OR NEW.reference_call_attempt_id IS NULL THEN
      RAISE EXCEPTION 'a reference reservation names exactly its reference call attempt' USING ERRCODE = 'SO001';
    END IF;
    SELECT rr.status, rr.fence, rr.lease_owner, rr.lease_expires_at > clock_timestamp() AS live,
           rr.execution_binding -> 'gateway_config' AS gw,
           a.fence AS afence, a.worker_id AS aworker, a.logical_request_key, e.unit
      INTO r FROM somnia.reference_call_attempts a JOIN somnia.reference_runs rr ON rr.id = a.run_id
      JOIN somnia.budget_envelopes e ON e.id = rr.envelope_id
     WHERE a.id = NEW.reference_call_attempt_id AND a.run_id = NEW.run_id FOR SHARE OF rr;
    IF NOT FOUND OR r.status <> 'running' OR NOT r.live OR r.fence <> r.afence OR r.lease_owner <> r.aworker THEN
      RAISE EXCEPTION 'stale or unauthorized reference reservation for run %', NEW.run_id USING ERRCODE = 'SO001';
    END IF;
    IF r.unit <> 'MOCK_MICRO' THEN
      RAISE EXCEPTION 'A2 reference runs reserve only MOCK_MICRO' USING ERRCODE = 'SO001';
    END IF;
    -- The hold is priced by exactly the gateway configuration bound to the run at claim (A2.1-R01): same provider,
    -- model, unit, limits and rates, and the upper bound they imply. A drifted gateway cannot reserve.
    IF r.gw IS NULL OR NEW.provider IS DISTINCT FROM r.gw ->> 'provider' OR NEW.model IS DISTINCT FROM r.gw ->> 'model'
       OR r.gw ->> 'unit' IS DISTINCT FROM 'MOCK_MICRO' OR (NEW.pricing_snapshot - 'bound') IS DISTINCT FROM r.gw
       OR NEW.amount_micro IS DISTINCT FROM (r.gw ->> 'max_input_tokens')::bigint * (r.gw ->> 'input_micro_per_token')::bigint
                                          + (r.gw ->> 'max_output_tokens')::bigint * (r.gw ->> 'output_micro_per_token')::bigint
    THEN
      RAISE EXCEPTION 'reference reservation for run % does not match the run''s bound gateway configuration', NEW.run_id
        USING ERRCODE = 'SO001';
    END IF;
    IF NEW.idempotency_key <> r.logical_request_key || ':' || NEW.reference_call_attempt_id::text THEN
      RAISE EXCEPTION 'reference reservation key must be <logical request key>:<call attempt>' USING ERRCODE = 'SO001';
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER reservation_owner_guard BEFORE INSERT ON reservations
  FOR EACH ROW EXECUTE FUNCTION reservation_owner_check();

-- A reference reservation is a gateway reservation: its provider request exists by commit.
CREATE FUNCTION reservation_request_required() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.reference_call_attempt_id IS NOT NULL
     AND NOT EXISTS (SELECT 1 FROM somnia.provider_requests q WHERE q.reservation_id = NEW.id) THEN
    RAISE EXCEPTION 'reference reservation % has no provider request', NEW.id USING ERRCODE = 'SO001';
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER reservation_has_request AFTER INSERT ON reservations DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION reservation_request_required();

-- Update: as 0001, plus owner, both attempt identities, provider, model and purpose are immutable.
CREATE OR REPLACE FUNCTION reservation_before_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.envelope_id <> OLD.envelope_id OR NEW.amount_micro <> OLD.amount_micro
     OR NEW.idempotency_key <> OLD.idempotency_key OR NEW.created_at <> OLD.created_at
     OR NEW.run_id IS DISTINCT FROM OLD.run_id OR NEW.pricing_snapshot <> OLD.pricing_snapshot
     OR NEW.stage_attempt_id IS DISTINCT FROM OLD.stage_attempt_id
     OR NEW.reference_call_attempt_id IS DISTINCT FROM OLD.reference_call_attempt_id
     OR NEW.provider <> OLD.provider OR NEW.model <> OLD.model OR NEW.purpose <> OLD.purpose THEN
    RAISE EXCEPTION 'reservation identity and amount are immutable' USING ERRCODE = 'SB002';
  END IF;
  IF NOT ((OLD.state = 'reserved' AND NEW.state IN ('settled', 'released', 'uncertain'))
          OR (OLD.state = 'uncertain' AND NEW.state = 'settled')) THEN
    RAISE EXCEPTION 'invalid reservation transition % -> %', OLD.state, NEW.state USING ERRCODE = 'SB002';
  END IF;
  IF (NEW.state = 'settled') <> (NEW.actual_micro IS NOT NULL) THEN
    RAISE EXCEPTION 'actual_micro must be set exactly when settling' USING ERRCODE = 'SB002';
  END IF;
  NEW.updated_at := clock_timestamp();
  RETURN NEW;
END $$;

-- A new provider request agrees with its fresh reservation: owner, attempt, provider/model, mock flag and key.
CREATE FUNCTION provider_request_check() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE rsv record;
BEGIN
  SELECT r.run_id, r.stage_attempt_id, r.reference_call_attempt_id, r.provider, r.model, r.idempotency_key, r.state,
         e.unit, a.logical_request_key
    INTO rsv FROM somnia.reservations r JOIN somnia.budget_envelopes e ON e.id = r.envelope_id
    LEFT JOIN somnia.reference_call_attempts a ON a.id = r.reference_call_attempt_id
   WHERE r.id = NEW.reservation_id;
  IF NOT FOUND OR rsv.run_id IS NULL OR rsv.run_id <> NEW.run_id
     OR rsv.stage_attempt_id IS DISTINCT FROM NEW.stage_attempt_id
     OR rsv.provider <> NEW.provider OR rsv.model <> NEW.model OR NEW.is_mock <> (rsv.unit = 'MOCK_MICRO')
     OR rsv.state <> 'reserved'
     OR rsv.idempotency_key <> NEW.request_key || ':' || coalesce(rsv.stage_attempt_id, rsv.reference_call_attempt_id)::text
     OR (rsv.reference_call_attempt_id IS NOT NULL AND rsv.logical_request_key <> NEW.request_key)
     OR (rsv.stage_attempt_id IS NULL AND rsv.reference_call_attempt_id IS NULL) THEN
    RAISE EXCEPTION 'provider request for reservation % does not agree with its owned, attempted reservation',
      NEW.reservation_id USING ERRCODE = 'SO001';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER provider_request_guard BEFORE INSERT ON provider_requests
  FOR EACH ROW EXECUTE FUNCTION provider_request_check();

-- A completion carries exactly its request's identity: owner, stage attempt, key, provider, model, mock flag and
-- prompt (NULL only for a request whose prompt was never stored). Lock order unchanged from 0003.
CREATE OR REPLACE FUNCTION provider_call_request_check() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM somnia.provider_requests q
                  WHERE q.reservation_id = NEW.reservation_id AND q.request_key = NEW.request_key
                    AND q.run_id IS NOT DISTINCT FROM NEW.run_id
                    AND q.stage_attempt_id IS NOT DISTINCT FROM NEW.stage_attempt_id
                    AND q.provider = NEW.provider AND q.model = NEW.model AND q.is_mock = NEW.is_mock
                    AND q.prompt_artifact IS NOT DISTINCT FROM NEW.prompt_artifact) THEN
    RAISE EXCEPTION 'provider call for reservation % has no matching provider request (identity and prompt)',
      NEW.reservation_id USING ERRCODE = 'SR001';
  END IF;
  PERFORM somnia.lock_logical_request(NEW.run_id, NEW.request_key);
  PERFORM 1 FROM somnia.reservations WHERE id = NEW.reservation_id FOR UPDATE;
  RETURN NEW;
END $$;

-- Send permits (C02): granted only to a newly inserted open permit, only while the hold is still reserved, the
-- request has no response and is not abandoned, the envelope tree is not frozen, and the claimant is the live
-- fenced lease holder (always for reference owners; for sleep owners whenever a fence is supplied, as the gateway
-- does). Python callers must still check that their INSERT actually inserted a row before sending.
CREATE OR REPLACE FUNCTION send_permit_check() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE q record; hold record; o text; r record;
BEGIN
  IF TG_OP = 'INSERT' THEN
    SELECT run_id, request_key INTO q FROM somnia.provider_requests WHERE reservation_id = NEW.reservation_id;
    PERFORM somnia.lock_logical_request(q.run_id, q.request_key);
    IF EXISTS (SELECT 1 FROM somnia.provider_request_abandonments WHERE reservation_id = NEW.reservation_id) THEN
      RAISE EXCEPTION 'request % was abandoned; no send permit', NEW.reservation_id USING ERRCODE = 'SR001';
    END IF;
    IF NEW.ended_at IS NOT NULL THEN
      RAISE EXCEPTION 'a send permit must start open' USING ERRCODE = 'SR001';
    END IF;
    SELECT kind INTO o FROM somnia.execution_owners WHERE id = q.run_id;
    IF o = 'reference' THEN
      SELECT rr.status, rr.fence, rr.lease_owner, rr.lease_expires_at > clock_timestamp() AS live,
             a.fence AS afence, a.worker_id AS aworker
        INTO r FROM somnia.reservations x2 JOIN somnia.reference_call_attempts a ON a.id = x2.reference_call_attempt_id
        JOIN somnia.reference_runs rr ON rr.id = a.run_id WHERE x2.id = NEW.reservation_id FOR SHARE OF rr;
      IF NOT FOUND OR r.status <> 'running' OR NOT r.live OR NEW.fence IS DISTINCT FROM r.fence
         OR NEW.worker_id IS DISTINCT FROM r.lease_owner OR r.afence <> r.fence OR r.aworker <> r.lease_owner THEN
        RAISE EXCEPTION 'stale or unauthorized send permit for reference reservation %', NEW.reservation_id
          USING ERRCODE = 'SO001';
      END IF;
    ELSIF NEW.fence IS NOT NULL THEN
      SELECT fence, lease_owner, lease_expires_at > clock_timestamp() AS live INTO r
        FROM somnia.sleep_runs WHERE id = q.run_id FOR SHARE;
      IF NOT FOUND OR r.fence <> NEW.fence OR NOT coalesce(r.live, false)
         OR (NEW.worker_id IS NOT NULL AND r.lease_owner IS DISTINCT FROM NEW.worker_id) THEN
        RAISE EXCEPTION 'stale send permit for sleep reservation % (fence %)', NEW.reservation_id, NEW.fence
          USING ERRCODE = 'SO001';
      END IF;
    END IF;
    SELECT state, envelope_id INTO hold FROM somnia.reservations WHERE id = NEW.reservation_id FOR UPDATE;
    IF hold.state <> 'reserved' THEN
      RAISE EXCEPTION 'no send permit: hold % is %', NEW.reservation_id, hold.state USING ERRCODE = 'SR001';
    END IF;
    IF EXISTS (SELECT 1 FROM somnia.provider_calls WHERE reservation_id = NEW.reservation_id) THEN
      RAISE EXCEPTION 'no send permit: request % already has a response', NEW.reservation_id USING ERRCODE = 'SR001';
    END IF;
    -- Freeze synchronization (A2.1-R01 / A21-R07). Opening a discrepancy applies its difference to the leaf and every
    -- ancestor (discrepancy_after_insert updates each envelope row, leaf to root, like reservations and settlements),
    -- so it holds the ROOT envelope row lock until it commits. Taking that same row in SHARE mode here, after the
    -- request and hold locks, orders the two: a freeze committed first is seen by the check below (a new statement
    -- with a fresh snapshot after the wait), and a grant that holds the root first commits before the freeze can.
    -- SHARE does not conflict with SHARE, so grants in one tree do not serialize each other.
    PERFORM 1 FROM somnia.budget_envelopes WHERE id = somnia.envelope_root(hold.envelope_id) FOR SHARE;
    IF EXISTS (SELECT 1 FROM somnia.billing_discrepancies d WHERE d.status = 'open'
                  AND d.root_envelope_id = somnia.envelope_root(hold.envelope_id)) THEN
      RAISE EXCEPTION 'budget frozen: open billing discrepancy in the envelope tree of %', hold.envelope_id
        USING ERRCODE = 'SB003';
    END IF;
  ELSIF OLD.ended_at IS NOT NULL OR NEW.ended_at IS NULL OR NEW.outcome IS NULL
        OR (NEW.reservation_id, NEW.fence, NEW.worker_id, NEW.started_at)
           IS DISTINCT FROM (OLD.reservation_id, OLD.fence, OLD.worker_id, OLD.started_at) THEN
    RAISE EXCEPTION 'a send permit can only be ended, once' USING ERRCODE = 'SR001';
  END IF;
  RETURN NEW;
END $$;

-- ---------------------------------------------------------------- admission rejections (append-only; no request text)
CREATE TABLE reference_admission_rejections (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id      uuid REFERENCES projects(id),
  envelope_id     uuid REFERENCES budget_envelopes(id),
  run_id          uuid,
  request_sha256  text CHECK (request_sha256 IS NULL OR request_sha256 ~ '^[0-9a-f]{64}$'),
  reason          text NOT NULL CHECK (reason IN ('invalid_request', 'commitment_mismatch', 'config_mismatch',
                    'unsupported_limit', 'unauthorized_program', 'project_envelope_mismatch', 'knowledge_rejected',
                    'identity_conflict', 'slot_already_admitted', 'retry_not_implemented',
                    'transient_supervisor_unavailable')),
  created_at      timestamptz NOT NULL DEFAULT clock_timestamp()
);
SELECT make_immutable('reference_admission_rejections');
