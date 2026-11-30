CREATE TABLE tactile_exhibits (code text PRIMARY KEY, title text NOT NULL);
CREATE TABLE exhibit_versions (
    exhibit_code text NOT NULL REFERENCES tactile_exhibits(code),
    version integer NOT NULL CHECK(version>0),
    plate_serial text NOT NULL UNIQUE,
    revised_by text NOT NULL REFERENCES users(username),
    PRIMARY KEY (exhibit_code,version)
);
CREATE TABLE star_markers (
    exhibit_code text NOT NULL,
    version integer NOT NULL,
    code text NOT NULL,
    label text NOT NULL,
    bead_mm double precision NOT NULL CHECK(bead_mm BETWEEN 1 AND 20),
    PRIMARY KEY (exhibit_code,version,code),
    FOREIGN KEY (exhibit_code,version) REFERENCES exhibit_versions(exhibit_code,version)
);
