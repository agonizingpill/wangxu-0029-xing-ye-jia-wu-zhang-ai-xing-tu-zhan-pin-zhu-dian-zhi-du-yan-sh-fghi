"""Register reference summaries under conservator credentials."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain.calibration import ExampleInput, add

router = APIRouter(tags=["Reference traces"])


@router.post("/reference-traces", status_code=201)
def register(body: ExampleInput, _actor=Depends(allow("admin"))):
    with transaction() as conn:
        return add(conn, body)
