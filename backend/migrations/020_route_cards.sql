CREATE TABLE route_cards (
    exhibit_code text NOT NULL,
    version integer NOT NULL,
    code text NOT NULL,
    orientation_note text NOT NULL,
    PRIMARY KEY (exhibit_code,version,code),
    FOREIGN KEY (exhibit_code,version) REFERENCES exhibit_versions(exhibit_code,version)
);
CREATE TABLE route_card_steps (
    exhibit_code text NOT NULL,
    version integer NOT NULL,
    card_code text NOT NULL,
    step integer NOT NULL CHECK(step>0),
    marker_code text NOT NULL,
    PRIMARY KEY (exhibit_code,version,card_code,step),
    FOREIGN KEY (exhibit_code,version,card_code) REFERENCES route_cards(exhibit_code,version,code),
    FOREIGN KEY (exhibit_code,version,marker_code) REFERENCES star_markers(exhibit_code,version,code)
);
