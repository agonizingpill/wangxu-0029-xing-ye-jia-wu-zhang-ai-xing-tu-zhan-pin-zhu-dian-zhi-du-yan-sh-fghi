"""Expose exhibit versions and physical bead dimensions."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain.exhibits import ExhibitInput, MarkerInput, VersionInput, add_marker, append_version, exhibit, latest, register

router = APIRouter(tags=["Tactile exhibits"])


@router.post("/exhibits", status_code=201)
def create(body: ExhibitInput, _actor=Depends(allow("admin"))):
    with transaction() as conn:
        return register(conn, body)


@router.post("/exhibits/{code}/versions", status_code=201)
def revise(code: str, body: VersionInput, actor=Depends(allow("admin"))):
    with transaction() as conn:
        return append_version(conn, code, body, actor["username"])


@router.get("/exhibits/{code}")
def header(code: str, _actor=Depends(allow())):
    with transaction() as conn:
        return {**exhibit(conn, code), "current_version": latest(conn, code)}


@router.post("/exhibits/{code}/versions/{version}/markers", status_code=201)
def marker(code: str, version: int, body: MarkerInput, _actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return add_marker(conn, code, version, body)
