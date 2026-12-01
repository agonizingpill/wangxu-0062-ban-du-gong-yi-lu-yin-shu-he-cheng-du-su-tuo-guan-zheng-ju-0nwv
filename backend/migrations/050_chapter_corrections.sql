CREATE TABLE chapter_correction_plans (
    chapter text PRIMARY KEY REFERENCES source_chapters(code),
    request_ref text NOT NULL UNIQUE,
    training_digest text NOT NULL CHECK(length(training_digest)=64),
    threshold double precision NOT NULL CHECK(threshold>0),
    replacement_count integer NOT NULL CHECK(replacement_count>=0),
    window_decisions jsonb NOT NULL,
    manifest_sha256 text NOT NULL CHECK(length(manifest_sha256)=64),
    decided_by text NOT NULL REFERENCES users(username),
    decided_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE chapter_correction_tickets (
    chapter text PRIMARY KEY REFERENCES source_chapters(code),
    plan text NOT NULL UNIQUE REFERENCES chapter_correction_plans(chapter),
    ticket_ref text NOT NULL UNIQUE,
    request_ref text NOT NULL UNIQUE,
    verified_grants text[] NOT NULL CHECK(cardinality(verified_grants)>=0),
    source_vaults text[] NOT NULL,
    manifest_sha256 text NOT NULL CHECK(length(manifest_sha256)=64),
    details jsonb NOT NULL,
    approved_by text NOT NULL REFERENCES users(username),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE chapter_ticket_requests (
    request_ref text PRIMARY KEY,
    chapter text NOT NULL REFERENCES source_chapters(code),
    ticket_ref text NOT NULL,
    result text NOT NULL CHECK(result IN ('issued','deferred')),
    chapter_ticket text REFERENCES chapter_correction_tickets(chapter),
    reason text,
    requested_by text NOT NULL REFERENCES users(username),
    created_at timestamptz NOT NULL DEFAULT now()
);
