"""Seed the East Pier planetarium exhibit and synthetic approved reading summaries."""
from random import Random


def seed(conn):
    conn.execute(
        "INSERT INTO tactile_exhibits (code,title) VALUES ('ORION-DEMO','东码头猎户触读盘') ON CONFLICT DO NOTHING"
    )
    conn.execute(
        "INSERT INTO exhibit_versions (exhibit_code,version,plate_serial,revised_by) "
        "VALUES ('ORION-DEMO',1,'PLATE-ORION-01','admin') ON CONFLICT DO NOTHING"
    )
    generator = Random(2907)
    readings = [(f"TOUCH-REF-{index:02}", generator.gauss(610, 60), generator.gauss(2.2, .35),
                 generator.uniform(.12, .62), generator.uniform(65, 160)) for index in range(1, 31)]
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO reference_trace_examples (code,median_dwell,p90_drift,mean_retries,dwell_range) "
            "VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING", readings,
        )
