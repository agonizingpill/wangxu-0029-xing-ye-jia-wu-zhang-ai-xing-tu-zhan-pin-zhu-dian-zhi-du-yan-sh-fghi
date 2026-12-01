"""Score the assembled blind reading once every step is present and settled.

The whole trajectory is always rescored under the original rules against the
current approved reference snapshot. Each recompute writes a new revision row;
rows withdrawn by later conflicts are retained for audit. An incomplete or
conflicted reading is skipped, and a revision that already has a score is never
scored again, so retries never create a trial reading or a duplicate score.
"""
from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain.calibration import snapshot
from domain.cards import card
from domain.exhibits import current_mutable
from domain.tactile_model import measure
from domain.traces import canonical_contacts


def evaluate(conn, trace_id):
    preliminary = conn.execute(
        "SELECT * FROM reader_traces WHERE id=%s", (trace_id,),
    ).fetchone()
    if preliminary is None:
        raise DomainError(404, "Tactile reader trace not found")

    reference = card(conn, preliminary["exhibit_code"], preliminary["version"], preliminary["card_code"])
    observations = canonical_contacts(conn, preliminary["id"])

    # Scoring is only for the agreed step count with every conflict settled.
    if preliminary["open_conflicts"] > 0 or len(observations) != len(reference["points"]):
        return {"trace_id": trace_id, "revision": preliminary["revision"],
                "outcome": "skipped_incomplete"}

    # Take the exhibit lock first, then the trace row, matching the write paths.
    current_mutable(conn, preliminary["exhibit_code"], preliminary["version"])
    head = conn.execute("SELECT * FROM reader_traces WHERE id=%s FOR UPDATE", (trace_id,)).fetchone()

    # Re-check under the trace lock in case a fragment landed in the meantime.
    observations = canonical_contacts(conn, head["id"])
    if head["open_conflicts"] > 0 or len(observations) != len(reference["points"]):
        return {"trace_id": trace_id, "revision": head["revision"], "outcome": "skipped_incomplete"}

    already = conn.execute(
        "SELECT id FROM trace_evaluations WHERE trace_id=%s AND revision=%s",
        (trace_id, head["revision"]),
    ).fetchone()
    if already is not None:
        # The same revision was already scored (a retried worker, for example):
        # do not add another trial reading or another score.
        return {"trace_id": trace_id, "revision": head["revision"], "outcome": "already_scored"}

    exact = [row["marker_code"] for row in observations] == [point["code"] for point in reference["points"]]
    samples, digest = snapshot(conn)
    score = measure(observations, samples)
    score.update({
        "complete_route": exact,
        "blindfolded": head["blindfolded"],
        "training_rows": len(samples),
        "steps": len(observations),
        "segment_sources": [
            dict(step=row["step"], marker_code=row["marker_code"]) for row in observations
        ],
    })
    eligible = exact and head["blindfolded"] and score["within_reference"]
    row = conn.execute(
        "INSERT INTO trace_evaluations (trace_id,revision,training_digest,report,eligible,status) "
        "VALUES (%s,%s,%s,%s,%s,'active') RETURNING *",
        (trace_id, head["revision"], digest, Jsonb(score), eligible),
    ).fetchone()
    return {**row, "outcome": "scored"}
