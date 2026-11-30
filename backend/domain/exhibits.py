"""Persist immutable plate versions and the tactile markers they contain."""
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from core.errors import DomainError

Ref = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Z0-9-]{3,40}$")]


class ExhibitInput(BaseModel):
    code: Ref
    title: str = Field(min_length=3, max_length=90)


class VersionInput(BaseModel):
    expected_previous: int = Field(ge=0)
    plate_serial: Ref


class MarkerInput(BaseModel):
    code: Ref
    label: str = Field(min_length=2, max_length=90)
    bead_mm: float = Field(ge=1, le=20)


def exhibit(conn, code, *, lock=False):
    query = "SELECT * FROM tactile_exhibits WHERE code=%s"
    found = conn.execute(query + (" FOR UPDATE" if lock else ""), (code,)).fetchone()
    if found is None:
        raise DomainError(404, "Tactile exhibit not found")
    return found


def latest(conn, code):
    return conn.execute(
        "SELECT coalesce(max(version),0) AS version FROM exhibit_versions WHERE exhibit_code=%s", (code,),
    ).fetchone()["version"]


def register(conn, body):
    return conn.execute(
        "INSERT INTO tactile_exhibits (code,title) VALUES (%s,%s) RETURNING *", (body.code, body.title),
    ).fetchone()


def append_version(conn, code, body, actor):
    exhibit(conn, code, lock=True)
    if latest(conn, code) != body.expected_previous:
        raise DomainError(409, "Exhibit revision conflict")
    return conn.execute(
        "INSERT INTO exhibit_versions (exhibit_code,version,plate_serial,revised_by) VALUES (%s,%s,%s,%s) RETURNING *",
        (code, body.expected_previous+1, body.plate_serial, actor),
    ).fetchone()


def current_mutable(conn, code, version):
    exhibit(conn, code, lock=True)
    if version < 1 or latest(conn, code) != version:
        raise DomainError(409, "Trace or card refers to a superseded exhibit version")
    locked = conn.execute(
        "SELECT 1 FROM access_declarations WHERE exhibit_code=%s AND version=%s", (code, version),
    ).fetchone()
    if locked:
        raise DomainError(409, "This exhibit version already has a frozen declaration")


def add_marker(conn, code, version, body):
    current_mutable(conn, code, version)
    return conn.execute(
        "INSERT INTO star_markers (exhibit_code,version,code,label,bead_mm) VALUES (%s,%s,%s,%s,%s) RETURNING *",
        (code, version, body.code, body.label, body.bead_mm),
    ).fetchone()
