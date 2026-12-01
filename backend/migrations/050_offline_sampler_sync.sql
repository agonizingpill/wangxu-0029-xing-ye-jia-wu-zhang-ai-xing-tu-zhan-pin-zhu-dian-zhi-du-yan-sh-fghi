-- The snapshot schema stored one whole trace per row. Fragmented offline
-- capture replaces that model; the tables below are rebuilt, so drop the old
-- shape first. Evaluations and contacts only reference those two tables.
DROP TABLE IF EXISTS trace_evaluations;
DROP TABLE IF EXISTS trace_contacts;
DROP TABLE IF EXISTS reader_traces;

-- Offline samplers record the same blind reading in fragments and sync them
-- after reconnecting. Fragments may arrive out of order and may overlap.
-- A reading is assembled by its original step numbers and scored only once the
-- full set of reference steps is present and every bead/reading conflict has
-- been adjudicated by a witnessing technician.

CREATE TABLE reader_traces (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    exhibit_code text NOT NULL,
    version integer NOT NULL,
    card_code text NOT NULL,
    reader_ref text NOT NULL,
    trial_ref text NOT NULL UNIQUE,
    blindfolded boolean NOT NULL,
    recorded_by text NOT NULL REFERENCES users(username),
    open_conflicts integer NOT NULL DEFAULT 0 CHECK (open_conflicts >= 0),
    revision integer NOT NULL DEFAULT 1 CHECK (revision > 0),
    FOREIGN KEY (exhibit_code,version,card_code) REFERENCES route_cards(exhibit_code,version,code),
    UNIQUE (exhibit_code,version,card_code,reader_ref)
);

CREATE TABLE trace_segments (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    trace_id bigint NOT NULL REFERENCES reader_traces(id) ON DELETE CASCADE,
    sampler_ref text NOT NULL,
    segment_ref text NOT NULL,
    step integer NOT NULL CHECK (step > 0),
    marker_code text NOT NULL,
    dwell_ms integer NOT NULL CHECK (dwell_ms BETWEEN 150 AND 3500),
    drift_mm double precision NOT NULL CHECK (drift_mm BETWEEN 0 AND 25),
    retries integer NOT NULL CHECK (retries BETWEEN 0 AND 10),
    received_at timestamptz NOT NULL DEFAULT now(),
    -- A retransmitted fragment step is the same row; a later fragment from the
    -- same sampler that carries a changed reading is appended, not collapsed.
    UNIQUE (trace_id, sampler_ref, segment_ref, step)
);
CREATE INDEX trace_segments_trace_idx ON trace_segments (trace_id, step);

-- One row per step whose two samplers disagree on the bead or on any reading.
-- Reopening a conflict (a fresh disagreement after adjudication) replaces the
-- prior row so open_conflicts always matches the live set.
CREATE TABLE trace_conflicts (
    trace_id bigint NOT NULL REFERENCES reader_traces(id) ON DELETE CASCADE,
    step integer NOT NULL CHECK (step > 0),
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved')),
    winning_sampler_ref text,
    override_marker_code text,
    override_dwell_ms integer CHECK (override_dwell_ms IS NULL OR override_dwell_ms BETWEEN 150 AND 3500),
    override_drift_mm double precision CHECK (override_drift_mm IS NULL OR override_drift_mm BETWEEN 0 AND 25),
    override_retries integer CHECK (override_retries IS NULL OR override_retries BETWEEN 0 AND 10),
    adjudicated_by text REFERENCES users(username),
    adjudicated_at timestamptz,
    PRIMARY KEY (trace_id, step),
    CHECK (
        status = 'open'
        OR (winning_sampler_ref IS NOT NULL)
        OR (override_dwell_ms IS NOT NULL AND override_drift_mm IS NOT NULL AND override_retries IS NOT NULL)
    )
);

-- Evaluations are never silently overwritten. A new conflict withdraws the
-- active score; a recompute after completion writes a fresh active row so the
-- whole history (withdrawn and active) stays auditable.
CREATE TABLE trace_evaluations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    trace_id bigint NOT NULL REFERENCES reader_traces(id),
    revision integer NOT NULL CHECK (revision > 0),
    training_digest text NOT NULL CHECK (length(training_digest) = 64),
    report jsonb NOT NULL CHECK (jsonb_typeof(report) = 'object'),
    eligible boolean NOT NULL,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'withdrawn')),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (trace_id, revision)
);
CREATE INDEX trace_evaluations_trace_idx ON trace_evaluations (trace_id, id);
