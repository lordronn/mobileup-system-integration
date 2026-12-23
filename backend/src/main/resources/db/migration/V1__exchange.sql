CREATE TABLE jobs (
    id uuid PRIMARY KEY,
    owner_id text NOT NULL,
    request_id uuid NOT NULL,
    recipient varchar(120) NOT NULL CHECK (length(recipient) > 0),
    type varchar(64) NOT NULL CHECK (length(type) > 0),
    parent_id uuid,
    status text NOT NULL DEFAULT 'QUEUED' CHECK (status IN ('QUEUED','ACCEPTED','ISSUED','REJECTED')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    accepted_at timestamptz,
    completed_at timestamptz,
    certificate_number text,
    issued_at timestamptz,
    issued_iso text, -- retain sub-microsecond precision of the external fact
    rejection text,
    observed_at timestamptz,
    checked_at timestamptz,
    check_outcome text CHECK (check_outcome IN ('FOUND','NOT_FOUND','UNKNOWN')),
    discrepancy bigint NOT NULL DEFAULT 0,
    blocked boolean NOT NULL DEFAULT false,
    UNIQUE (owner_id,request_id),
    UNIQUE (id,owner_id),
    FOREIGN KEY (parent_id,owner_id) REFERENCES jobs(id,owner_id),
    CHECK ((status IN ('ISSUED','REJECTED')) = (completed_at IS NOT NULL)),
    CHECK ((status = 'ISSUED') = (certificate_number IS NOT NULL)),
    CHECK ((status = 'ISSUED') = (issued_at IS NOT NULL)),
    CHECK ((status = 'ISSUED') = (issued_iso IS NOT NULL)),
    CHECK ((status = 'REJECTED') = (rejection IS NOT NULL)),
    CHECK ((status = 'QUEUED') = (observed_at IS NULL))
);
CREATE INDEX jobs_owner_created ON jobs(owner_id,created_at DESC,id);
CREATE INDEX jobs_created ON jobs(created_at DESC,id);
CREATE INDEX jobs_parent ON jobs(parent_id);
CREATE INDEX jobs_report ON jobs(owner_id,issued_at DESC,id) WHERE status='ISSUED';
CREATE INDEX jobs_number ON jobs(certificate_number) WHERE certificate_number IS NOT NULL;

-- A NULL due_at parks work after a permanent failure. Manual recovery keeps
-- the suspension in force until the action has actually succeeded.
CREATE TABLE work (
    job_id uuid NOT NULL REFERENCES jobs,
    action text NOT NULL CHECK (action IN ('PUT','GET')),
    due_at timestamptz,
    earliest timestamptz,
    suspended boolean NOT NULL DEFAULT false,
    manual boolean NOT NULL DEFAULT false,
    failures integer NOT NULL DEFAULT 0,
    lease_id uuid,
    PRIMARY KEY(job_id,action)
);
CREATE INDEX work_due ON work(due_at) WHERE due_at IS NOT NULL;

CREATE TABLE events (
    event_id uuid PRIMARY KEY,
    canonical text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE problems (
    id uuid PRIMARY KEY,
    job_id uuid REFERENCES jobs,
    boundary text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('DELIVERY','DELAY','RECONCILIATION','PROTOCOL','CONFLICT','INBOUND')),
    reason text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    version bigint NOT NULL DEFAULT 1,
    defer_until timestamptz,
    defer_reason text,
    resolved boolean NOT NULL DEFAULT false,
    CHECK ((kind='INBOUND') = (job_id IS NULL)),
    CHECK ((defer_reason IS NULL) = (defer_until IS NULL))
);
CREATE UNIQUE INDEX problems_open ON problems(job_id,boundary,kind) WHERE NOT resolved;
CREATE INDEX problems_job ON problems(job_id);
CREATE INDEX problems_deadline ON problems(defer_until) WHERE NOT resolved;
CREATE VIEW problem_states AS
SELECT *, CASE WHEN resolved THEN 'RESOLVED'
               WHEN defer_until > statement_timestamp() THEN 'DEFERRED'
               ELSE 'ACTIVE' END AS state FROM problems;

-- The append-only history includes claim and outcome as separate records.
-- A claim without an outcome remains visible even after lease recovery.
CREATE TABLE history (
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at timestamptz NOT NULL DEFAULT clock_timestamp(),
    job_id uuid REFERENCES jobs,
    problem_id uuid REFERENCES problems,
    actor text NOT NULL,
    action text NOT NULL,
    message text NOT NULL,
    attempt_id uuid,
    event_id uuid,
    public_message text,
    CHECK (job_id IS NOT NULL OR problem_id IS NOT NULL)
);
CREATE INDEX history_job ON history(job_id,seq);
CREATE INDEX history_problem ON history(problem_id,seq);
CREATE INDEX history_event ON history(event_id,seq) WHERE event_id IS NOT NULL;
