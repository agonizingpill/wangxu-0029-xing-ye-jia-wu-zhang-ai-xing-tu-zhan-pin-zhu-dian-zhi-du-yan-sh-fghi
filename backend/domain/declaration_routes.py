"""Expose conservator signoff and signed route evidence."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain.declarations import DeclarationInput, certify, declaration

router = APIRouter(tags=["Accessibility declarations"])


@router.post("/exhibits/{code}/versions/{version}/declaration", status_code=201)
def sign(code: str, version: int, body: DeclarationInput, actor=Depends(allow("admin"))):
    with transaction() as conn:
        return certify(conn, code, version, body, actor["username"])


@router.get("/exhibits/{code}/versions/{version}/declaration")
def signed(code: str, version: int, _actor=Depends(allow())):
    with transaction() as conn:
        return declaration(conn, code, version)
