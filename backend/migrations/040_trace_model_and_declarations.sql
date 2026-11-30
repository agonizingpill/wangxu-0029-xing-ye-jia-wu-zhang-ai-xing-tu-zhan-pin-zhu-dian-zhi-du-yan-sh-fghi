CREATE TABLE reference_trace_examples (
    code text PRIMARY KEY,
    median_dwell double precision NOT NULL CHECK(median_dwell BETWEEN 150 AND 3500),
    p90_drift double precision NOT NULL CHECK(p90_drift BETWEEN 0 AND 25),
    mean_retries double precision NOT NULL CHECK(mean_retries BETWEEN 0 AND 10),
    dwell_range double precision NOT NULL CHECK(dwell_range BETWEEN 0 AND 3350)
);
CREATE TABLE trace_evaluations (
    trace_id bigint PRIMARY KEY REFERENCES reader_traces(id),
    training_digest text NOT NULL CHECK(length(training_digest)=64),
    report jsonb NOT NULL CHECK(jsonb_typeof(report)='object'),
    eligible boolean NOT NULL
);
CREATE TABLE access_declarations (
    exhibit_code text NOT NULL,
    version integer NOT NULL,
    declaration_ref text NOT NULL UNIQUE,
    route_evidence jsonb NOT NULL CHECK(jsonb_typeof(route_evidence)='array'),
    issued_by text NOT NULL REFERENCES users(username),
    issued_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (exhibit_code,version),
    FOREIGN KEY (exhibit_code,version) REFERENCES exhibit_versions(exhibit_code,version)
);
