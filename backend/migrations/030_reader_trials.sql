CREATE TABLE reader_traces (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    exhibit_code text NOT NULL,
    version integer NOT NULL,
    card_code text NOT NULL,
    reader_ref text NOT NULL,
    trial_ref text NOT NULL UNIQUE,
    blindfolded boolean NOT NULL,
    recorded_by text NOT NULL REFERENCES users(username),
    FOREIGN KEY (exhibit_code,version,card_code) REFERENCES route_cards(exhibit_code,version,code),
    UNIQUE (exhibit_code,version,card_code,reader_ref)
);
CREATE TABLE trace_contacts (
    trace_id bigint NOT NULL REFERENCES reader_traces(id),
    step integer NOT NULL CHECK(step>0),
    marker_code text NOT NULL,
    dwell_ms integer NOT NULL CHECK(dwell_ms BETWEEN 150 AND 3500),
    drift_mm double precision NOT NULL CHECK(drift_mm BETWEEN 0 AND 25),
    retries integer NOT NULL CHECK(retries BETWEEN 0 AND 10),
    PRIMARY KEY (trace_id,step)
);
