CREATE TABLE scenarios (
    recipient text PRIMARY KEY,
    mode text NOT NULL CHECK (mode IN (
        'NORMAL', 'UNAVAILABLE', 'DELAY_EXECUTION', 'LOSE_RESPONSE',
        'HOLD_CALLBACK', 'DUPLICATE', 'REVERSE', 'MALFORMED',
        'AUTH_ERROR', 'BAD_REQUEST', 'CONFLICT', 'RATE_LIMIT', 'MISSING'
    ))
);

CREATE TABLE operations (
    id uuid PRIMARY KEY,
    recipient text NOT NULL,
    type text NOT NULL,
    status text NOT NULL DEFAULT 'ACCEPTED' CHECK (status IN ('ACCEPTED', 'ISSUED', 'REJECTED')),
    accepted_at timestamptz NOT NULL DEFAULT now(),
    execute_after timestamptz NOT NULL DEFAULT (now() + interval '500 milliseconds'),
    rejection text,
    CHECK ((status = 'REJECTED') = (rejection IS NOT NULL))
);
CREATE INDEX operations_ready ON operations(execute_after, id) WHERE status = 'ACCEPTED';

CREATE SEQUENCE certificate_numbers;
CREATE TABLE certificates (
    operation_id uuid PRIMARY KEY REFERENCES operations(id),
    number text NOT NULL UNIQUE DEFAULT ('CERT-' || nextval('certificate_numbers')::text),
    issued_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE requests (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    operation_id uuid NOT NULL,
    attempt_id uuid NOT NULL,
    method text NOT NULL CHECK (method IN ('PUT','GET')),
    received_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX requests_operation ON requests(operation_id, received_at);
CREATE INDEX requests_attempt ON requests(attempt_id);

CREATE TABLE notifications (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    operation_id uuid NOT NULL REFERENCES operations(id),
    step integer NOT NULL CHECK (step > 0),
    event_id uuid NOT NULL,
    payload text NOT NULL,
    state text NOT NULL DEFAULT 'PENDING' CHECK (state IN ('PENDING', 'DELIVERED', 'PERMANENT')),
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    lease_id uuid,
    lease_until timestamptz,
    last_attempt_at timestamptz,
    last_http_status integer,
    diagnostic text,
    UNIQUE (operation_id, step),
    CHECK ((lease_id IS NULL) = (lease_until IS NULL)),
    CHECK (state = 'PENDING' OR lease_id IS NULL)
);
CREATE INDEX notifications_ready ON notifications(next_attempt_at, lease_until, id) WHERE state = 'PENDING';
CREATE INDEX notifications_pending_operation ON notifications(operation_id, step) WHERE state = 'PENDING';

CREATE TABLE notification_attempts (
    attempt_id uuid PRIMARY KEY,
    notification_id bigint NOT NULL REFERENCES notifications(id),
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    http_status integer,
    diagnostic text
);
CREATE INDEX notification_attempts_notification ON notification_attempts(notification_id, started_at);
