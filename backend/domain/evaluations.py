"""Combine measured trace quality with exact card coverage."""
from psycopg.types.json import Jsonb

from domain.calibration import snapshot
from domain.cards import card
from domain.exhibits import current_mutable
from domain.tactile_model import measure
from domain.traces import trace


def evaluate(conn, trace_id):
    attempt = trace(conn, trace_id)
    code, version = attempt["exhibit_code"], attempt["version"]
    current_mutable(conn, code, version)
    reference = card(conn, code, version, attempt["card_code"])
    observations = attempt["contacts"]
    samples, digest = snapshot(conn)
    score = measure(observations, samples)
    exact = [row["marker_code"] for row in observations] == [point["code"] for point in reference["points"]]
    score.update({"complete_route": exact, "blindfolded": attempt["blindfolded"], "training_rows": len(samples)})
    eligible = exact and attempt["blindfolded"] and score["within_reference"]
    return conn.execute(
        "INSERT INTO trace_evaluations (trace_id,training_digest,report,eligible) VALUES (%s,%s,%s,%s) RETURNING *",
        (trace_id, digest, Jsonb(score), eligible),
    ).fetchone()
