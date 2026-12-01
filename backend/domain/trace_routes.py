"""Offline sampler fragment sync, technician adjudication and reading review."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from core.errors import DomainError
from domain.traces import (
    AdjudicationInput,
    SegmentSyncInput,
    adjudicate,
    canonical_contacts,
    status,
    sync,
    trace,
)

router = APIRouter(tags=["Witnessed tactile reading"])


@router.post("/exhibits/{code}/versions/{version}/cards/{card_code}/reading-segments", status_code=202)
def push_segments(code: str, version: int, card_code: str, body: SegmentSyncInput,
                  actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return sync(conn, code, version, card_code, body, actor["username"])


@router.post("/traces/{trace_id}/conflicts/{step}/adjudication", status_code=200)
def resolve_conflict(trace_id: int, step: int, body: AdjudicationInput,
                     actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return adjudicate(conn, trace_id, step, body, actor["username"])


@router.get("/traces/{trace_id}/status")
def reading_status(trace_id: int, _actor=Depends(allow())):
    with transaction() as conn:
        return status(conn, trace_id)


@router.get("/traces/{trace_id}/scoring-fragments")
def scoring_fragments(trace_id: int, _actor=Depends(allow())):
    """The deduplicated, adjudicated contacts actually fed to the scorer."""
    with transaction() as conn:
        head = conn.execute(
            "SELECT exhibit_code,version,card_code,open_conflicts,revision FROM reader_traces WHERE id=%s",
            (trace_id,),
        ).fetchone()
        if head is None:
            raise DomainError(404, "Tactile reader trace not found")
        contacts = canonical_contacts(conn, trace_id)
        return {"trace_id": trace_id, "revision": head["revision"],
                "open_conflicts": head["open_conflicts"], "contacts": contacts}


@router.get("/traces/{trace_id}")
def inspect(trace_id: int, _actor=Depends(allow())):
    with transaction() as conn:
        return trace(conn, trace_id)
