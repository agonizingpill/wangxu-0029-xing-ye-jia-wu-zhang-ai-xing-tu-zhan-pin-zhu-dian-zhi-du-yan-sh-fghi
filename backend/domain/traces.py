"""Store physical contacts from a blinded reader's observed path."""
from pydantic import BaseModel, Field

from core.errors import DomainError
from core.jobs import enqueue
from domain.cards import card
from domain.exhibits import Ref, current_mutable


class Contact(BaseModel):
    marker_code: Ref
    dwell_ms: int = Field(ge=150, le=3500)
    drift_mm: float = Field(ge=0, le=25)
    retries: int = Field(ge=0, le=10)


class TraceInput(BaseModel):
    reader_ref: Ref
    trial_ref: Ref
    blindfolded: bool
    contacts: list[Contact] = Field(min_length=1, max_length=18)


def trace(conn, trace_id):
    head = conn.execute("SELECT * FROM reader_traces WHERE id=%s", (trace_id,)).fetchone()
    if head is None:
        raise DomainError(404, "Tactile reader trace not found")
    contacts = conn.execute(
        "SELECT step,marker_code,dwell_ms,drift_mm,retries FROM trace_contacts WHERE trace_id=%s ORDER BY step",
        (trace_id,),
    ).fetchall()
    report = conn.execute(
        "SELECT training_digest,report,eligible FROM trace_evaluations WHERE trace_id=%s", (trace_id,),
    ).fetchone()
    return {**head, "contacts": contacts, "evaluation": report}


def record(conn, code, version, card_code, body, actor):
    current_mutable(conn, code, version)
    card(conn, code, version, card_code)
    head = conn.execute(
        "INSERT INTO reader_traces (exhibit_code,version,card_code,reader_ref,trial_ref,blindfolded,recorded_by) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id",
        (code, version, card_code, body.reader_ref, body.trial_ref, body.blindfolded, actor),
    ).fetchone()
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO trace_contacts (trace_id,step,marker_code,dwell_ms,drift_mm,retries) VALUES (%s,%s,%s,%s,%s,%s)",
            [(head["id"], i, touch.marker_code, touch.dwell_ms, touch.drift_mm, touch.retries)
             for i, touch in enumerate(body.contacts, 1)],
        )
    return {"trace_id": head["id"], "job": enqueue(conn, "score_tactile_path", {"trace_id": head["id"]})}
