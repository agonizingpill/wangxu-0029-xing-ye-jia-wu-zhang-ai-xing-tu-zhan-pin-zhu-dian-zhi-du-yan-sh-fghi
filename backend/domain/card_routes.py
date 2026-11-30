"""Expose immutable route point reference cards."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain.cards import CardInput, add_card, card

router = APIRouter(tags=["Reference cards"])


@router.post("/exhibits/{code}/versions/{version}/cards", status_code=201)
def create(code: str, version: int, body: CardInput, _actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return add_card(conn, code, version, body)


@router.get("/exhibits/{code}/versions/{version}/cards/{card_code}")
def read(code: str, version: int, card_code: str, _actor=Depends(allow())):
    with transaction() as conn:
        return card(conn, code, version, card_code)
