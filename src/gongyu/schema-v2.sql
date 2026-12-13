-- Gongyu ledger schema v2.
-- Avoid STRICT tables to support SQLite releases before 3.37.
PRAGMA foreign_keys = ON;
BEGIN IMMEDIATE;
PRAGMA application_id = 0x474f4e47;
PRAGMA user_version = 2;

CREATE TABLE roles (
    name TEXT PRIMARY KEY NOT NULL
        CHECK (name GLOB '[a-z]*' AND name NOT GLOB '*[^a-z0-9-]*'),
    definition TEXT NOT NULL CHECK (trim(definition) <> ''),
    verification TEXT NOT NULL CHECK (trim(verification) <> ''),
    builtin INTEGER NOT NULL CHECK (builtin IN (0,1))
);

CREATE TABLE agents (
    id INTEGER PRIMARY KEY,
    harness TEXT NOT NULL CHECK (trim(harness) <> ''),
    route TEXT NOT NULL CHECK (trim(route) <> ''),
    model TEXT NOT NULL CHECK (trim(model) <> ''),
    effort TEXT NOT NULL CHECK (trim(effort) NOT IN ('','unspecified')),
    UNIQUE (harness, route, model, effort)
);

CREATE TABLE bindings (
    id INTEGER PRIMARY KEY,
    agent_id INTEGER NOT NULL REFERENCES agents,
    role TEXT NOT NULL REFERENCES roles(name),
    state TEXT NOT NULL DEFAULT 'untested'
        CHECK (state IN ('untested','trial','qualified','retired')),
    is_primary INTEGER NOT NULL DEFAULT 0
        CHECK (is_primary IN (0,1) AND (is_primary=0 OR (state='qualified' AND owner_excluded=0))),
    owner_excluded INTEGER NOT NULL DEFAULT 0
        CHECK (owner_excluded IN (0,1) AND (owner_excluded=0 OR state='retired')),
    last_verified_at TEXT,
    verified_version TEXT NOT NULL DEFAULT '',
    version_changed INTEGER NOT NULL DEFAULT 0 CHECK (version_changed IN (0,1)),
    UNIQUE (agent_id, role)
);
CREATE UNIQUE INDEX one_primary_per_role ON bindings(role) WHERE is_primary=1;

CREATE TABLE events (
    id INTEGER PRIMARY KEY AUTOINCREMENT CHECK (id>0),
    kind TEXT NOT NULL CHECK (kind IN ('assignment','assessment','transition','decision')),
    binding_id INTEGER REFERENCES bindings,
    created_at TEXT NOT NULL CHECK (created_at <> ''),
    CHECK (kind='decision' OR binding_id IS NOT NULL)
);
CREATE INDEX events_by_binding ON events(binding_id,id);

CREATE TABLE assignments (
    event_id INTEGER PRIMARY KEY REFERENCES events,
    attempt_id TEXT NOT NULL UNIQUE CHECK (trim(attempt_id) <> ''),
    task_id TEXT NOT NULL CHECK (trim(task_id) <> ''),
    mode TEXT NOT NULL CHECK (mode IN ('primary','co-review','shadow-trial')),
    trust_level TEXT NOT NULL CHECK (trust_level IN ('trusted','untrusted-external')),
    harness_version TEXT NOT NULL,
    brief TEXT NOT NULL,
    reason TEXT NOT NULL,
    terminal_id TEXT NOT NULL,
    worktree TEXT NOT NULL
);
CREATE INDEX assignments_by_task ON assignments(task_id);

CREATE TABLE assessments (
    event_id INTEGER PRIMARY KEY REFERENCES events,
    attempt_id TEXT NOT NULL REFERENCES assignments(attempt_id),
    outcome TEXT NOT NULL CHECK (outcome IN ('pass','material_failure','inconclusive')),
    assessor TEXT NOT NULL CHECK (trim(assessor) <> ''),
    reason TEXT NOT NULL,
    evidence TEXT NOT NULL,
    target_rev TEXT NOT NULL,
    true_catches INTEGER NOT NULL CHECK (typeof(true_catches)='integer' AND true_catches>=0),
    false_positives INTEGER NOT NULL CHECK (typeof(false_positives)='integer' AND false_positives>=0),
    rework INTEGER NOT NULL CHECK (typeof(rework)='integer' AND rework>=0),
    scope_clean INTEGER CHECK (scope_clean IN (0,1)),
    elapsed_s REAL CHECK (elapsed_s IS NULL OR
        (typeof(elapsed_s)='real' AND elapsed_s BETWEEN 0 AND 1.7976931348623157e308)),
    supersedes INTEGER UNIQUE REFERENCES assessments(event_id) CHECK (supersedes<event_id),
    guardrail_breach INTEGER NOT NULL CHECK (guardrail_breach IN (0,1)),
    lesson TEXT NOT NULL
);
CREATE INDEX assessments_by_attempt ON assessments(attempt_id);

CREATE TABLE transitions (
    event_id INTEGER PRIMARY KEY REFERENCES events,
    from_state TEXT NOT NULL CHECK (from_state IN ('untested','trial','qualified','retired')),
    to_state TEXT NOT NULL CHECK (to_state IN ('untested','trial','qualified','retired')),
    cause INTEGER NOT NULL REFERENCES events CHECK (cause<event_id),
    CHECK (from_state<>to_state)
);

CREATE TABLE decisions (
    event_id INTEGER PRIMARY KEY REFERENCES events,
    action TEXT NOT NULL CHECK (action IN ('promote-primary','clear-primary','retire',
        'retest','approve-grant','cooldown','revoke')),
    actor TEXT NOT NULL CHECK (actor IN ('owner','tech-lead','automatic')),
    reason TEXT NOT NULL CHECK (trim(reason)<>''),
    attempt_id TEXT REFERENCES assignments(attempt_id),
    grant_target TEXT CHECK (trim(grant_target)<>'' AND instr(grant_target,'*')=0),
    expires_at TEXT,
    agent_id INTEGER REFERENCES agents,
    pool_route TEXT CHECK (trim(pool_route)<>''),
    pool_harness TEXT CHECK (trim(pool_harness)<>''),
    revokes INTEGER UNIQUE REFERENCES decisions(event_id) CHECK (revokes<event_id),
    CHECK (actor<>'automatic' OR action='clear-primary'),
    CHECK (action<>'approve-grant' OR actor='owner'),
    CHECK ((action='approve-grant')=(grant_target IS NOT NULL)),
    CHECK ((action IN ('approve-grant','cooldown'))=(expires_at IS NOT NULL)),
    CHECK ((action='revoke')=(revokes IS NOT NULL)),
    CHECK (action='cooldown' OR (agent_id IS NULL AND pool_route IS NULL)),
    CHECK ((pool_route IS 'default')=(pool_harness IS NOT NULL))
);
CREATE INDEX decisions_active ON decisions(action,expires_at);

CREATE TABLE decision_evidence (
    decision_id INTEGER NOT NULL REFERENCES decisions(event_id),
    ord INTEGER NOT NULL CHECK (typeof(ord)='integer' AND ord>=0),
    assessment_id INTEGER NOT NULL REFERENCES assessments(event_id),
    PRIMARY KEY (decision_id,ord),
    CHECK (assessment_id<decision_id)
);

CREATE TABLE harness_settings (
    harness TEXT PRIMARY KEY NOT NULL CHECK (trim(harness)<>''),
    default_route TEXT NOT NULL DEFAULT 'default' CHECK (trim(default_route)<>''),
    updated_at TEXT NOT NULL
);
CREATE TABLE capabilities (
    name TEXT PRIMARY KEY NOT NULL
        CHECK (name GLOB '[a-z]*' AND name NOT GLOB '*[^a-z0-9-]*'),
    description TEXT NOT NULL CHECK (trim(description) <> ''),
    builtin INTEGER NOT NULL CHECK (builtin IN (0,1))
);
CREATE TABLE harness_capabilities (
    harness TEXT NOT NULL REFERENCES harness_settings(harness) ON DELETE CASCADE,
    capability TEXT NOT NULL REFERENCES capabilities(name),
    PRIMARY KEY (harness,capability)
);
CREATE TABLE primary_lead (
    id INTEGER PRIMARY KEY CHECK (id=1),
    agent_id INTEGER NOT NULL REFERENCES agents(id) ON DELETE RESTRICT,
    updated_at TEXT NOT NULL
);
CREATE TABLE acceptances (
    id INTEGER PRIMARY KEY,
    harness TEXT NOT NULL CHECK (trim(harness)<>''),
    harness_version TEXT NOT NULL CHECK (trim(harness_version)<>''),
    route TEXT NOT NULL CHECK (trim(route)<>''),
    launch_mode TEXT NOT NULL CHECK (launch_mode IN ('worker','lead')),
    result TEXT NOT NULL CHECK (result IN ('pass','fail')),
    report TEXT NOT NULL CHECK (trim(report)<>''),
    actor TEXT NOT NULL CHECK (actor IN ('owner','tech-lead')),
    created_at TEXT NOT NULL
);
CREATE INDEX acceptances_latest ON acceptances(harness,route,launch_mode,id);

CREATE TRIGGER assignment_header BEFORE INSERT ON assignments
WHEN NOT EXISTS (SELECT 1 FROM events WHERE id=NEW.event_id AND kind='assignment')
BEGIN
    SELECT RAISE(ABORT,'invalid assignment event');
END;

CREATE TRIGGER assessment_header BEFORE INSERT ON assessments
BEGIN
    SELECT RAISE(ABORT,'invalid assessment event or attempt') WHERE NOT EXISTS (
        SELECT 1 FROM events e JOIN assignments a ON a.attempt_id=NEW.attempt_id
        JOIN events src ON src.id=a.event_id
        WHERE e.id=NEW.event_id AND e.kind='assessment'
          AND src.binding_id=e.binding_id AND src.id<e.id
    );
    SELECT RAISE(ABORT,'invalid correction') WHERE NEW.supersedes IS NOT NULL
    AND NOT EXISTS (
        SELECT 1 FROM assessments s JOIN events prev ON prev.id=s.event_id
        JOIN events cur ON cur.id=NEW.event_id
        JOIN assignments a ON a.attempt_id=s.attempt_id
        JOIN assignments b ON b.attempt_id=NEW.attempt_id
        WHERE s.event_id=NEW.supersedes AND s.guardrail_breach=0
          AND prev.binding_id=cur.binding_id AND a.task_id=b.task_id
    );
END;

CREATE TRIGGER transition_header BEFORE INSERT ON transitions
WHEN NOT EXISTS (
    SELECT 1 FROM events e JOIN events src ON src.id=NEW.cause
    LEFT JOIN decisions d ON d.event_id=src.id
    WHERE e.id=NEW.event_id AND e.kind='transition' AND e.binding_id=src.binding_id
      AND (src.kind='assessment' OR d.action IN ('promote-primary','retire','retest'))
)
BEGIN
    SELECT RAISE(ABORT,'invalid transition event or cause');
END;

CREATE TRIGGER decision_header BEFORE INSERT ON decisions
BEGIN
    SELECT RAISE(ABORT,'invalid decision event or target') WHERE NOT EXISTS (
        SELECT 1 FROM events e WHERE e.id=NEW.event_id AND e.kind='decision'
        AND (NEW.expires_at IS NULL OR NEW.expires_at>e.created_at)
        AND CASE NEW.action
            WHEN 'cooldown' THEN (e.binding_id IS NOT NULL)
                + (NEW.agent_id IS NOT NULL) + (NEW.pool_route IS NOT NULL) = 1
            WHEN 'approve-grant' THEN 1
            WHEN 'revoke' THEN e.binding_id IS NULL
            ELSE e.binding_id IS NOT NULL END
        AND (NEW.attempt_id IS NULL OR EXISTS (
            SELECT 1 FROM assignments a JOIN events src ON src.id=a.event_id
            WHERE a.attempt_id=NEW.attempt_id AND src.binding_id=e.binding_id AND src.id<e.id
        ))
    );
    SELECT RAISE(ABORT,'inactive or invalid revoke target') WHERE NEW.action='revoke'
    AND NOT EXISTS (
        SELECT 1 FROM decisions d JOIN events e ON e.id=NEW.event_id
        WHERE d.event_id=NEW.revokes AND d.action IN ('approve-grant','cooldown')
          AND d.expires_at>e.created_at
    );
END;
-- Ordinary corrections append records. Removal explicitly deletes approved rows.
CREATE TRIGGER immutable_agents BEFORE UPDATE ON agents BEGIN
    SELECT RAISE(ABORT, 'agent identity is immutable; register a new agent');
END;
CREATE TRIGGER immutable_binding_identity BEFORE UPDATE OF id, agent_id, role ON bindings BEGIN
    SELECT RAISE(ABORT, 'binding identity is immutable');
END;
CREATE TRIGGER immutable_events BEFORE UPDATE ON events BEGIN
    SELECT RAISE(ABORT, 'events are immutable');
END;
CREATE TRIGGER immutable_assignments BEFORE UPDATE ON assignments BEGIN
    SELECT RAISE(ABORT, 'assignments are immutable');
END;
CREATE TRIGGER immutable_assessments BEFORE UPDATE ON assessments BEGIN
    SELECT RAISE(ABORT, 'append a correcting assessment');
END;
CREATE TRIGGER immutable_transitions BEFORE UPDATE ON transitions BEGIN
    SELECT RAISE(ABORT, 'transitions are audit records');
END;
CREATE TRIGGER immutable_decisions BEFORE UPDATE ON decisions BEGIN
    SELECT RAISE(ABORT, 'append a decision or revoke');
END;
CREATE TRIGGER immutable_evidence BEFORE UPDATE ON decision_evidence BEGIN
    SELECT RAISE(ABORT, 'decision evidence is immutable');
END;
CREATE TRIGGER immutable_acceptances BEFORE UPDATE ON acceptances BEGIN
    SELECT RAISE(ABORT, 'append a new acceptance result');
END;
COMMIT;
