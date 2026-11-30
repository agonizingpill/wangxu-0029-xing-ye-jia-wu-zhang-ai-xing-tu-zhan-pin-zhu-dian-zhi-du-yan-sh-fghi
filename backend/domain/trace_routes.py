"""Expose witnessed trace intake and review outputs."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain.traces import TraceInput, record, trace

router = APIRouter(tags=["Witnessed tactile reading"])


@router.post("/exhibits/{code}/versions/{version}/cards/{card_code}/traces", status_code=202)
def submit(code: str, version: int, card_code: str, body: TraceInput, actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return record(conn, code, version, card_code, body, actor["username"])


@router.get("/traces/{trace_id}")
def inspect(trace_id: int, _actor=Depends(allow())):
    with transaction() as conn:
        return trace(conn, trace_id)
