"""Create immutable ordered bead-point reference cards."""
from pydantic import BaseModel, Field

from core.errors import DomainError
from domain.exhibits import Ref, current_mutable


class CardInput(BaseModel):
    code: Ref
    orientation_note: str = Field(min_length=6, max_length=240)
    markers: list[Ref] = Field(min_length=3, max_length=12)


def card(conn, code, version, card_code):
    header = conn.execute(
        "SELECT * FROM route_cards WHERE exhibit_code=%s AND version=%s AND code=%s", (code, version, card_code),
    ).fetchone()
    if header is None:
        raise DomainError(404, "Reference card not found for this exhibit version")
    rows = conn.execute(
        "SELECT s.step,m.code,m.label,m.bead_mm FROM route_card_steps s JOIN star_markers m "
        "ON (m.exhibit_code,m.version,m.code)=(s.exhibit_code,s.version,s.marker_code) "
        "WHERE s.exhibit_code=%s AND s.version=%s AND s.card_code=%s ORDER BY s.step",
        (code, version, card_code),
    ).fetchall()
    return {**header, "points": rows}


def add_card(conn, code, version, body):
    current_mutable(conn, code, version)
    if len(set(body.markers)) != len(body.markers):
        raise DomainError(422, "Each bead should appear only once on a reference card")
    conn.execute(
        "INSERT INTO route_cards (exhibit_code,version,code,orientation_note) VALUES (%s,%s,%s,%s)",
        (code, version, body.code, body.orientation_note),
    )
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO route_card_steps (exhibit_code,version,card_code,step,marker_code) VALUES (%s,%s,%s,%s,%s)",
            [(code, version, body.code, i, marker) for i, marker in enumerate(body.markers, 1)],
        )
    return card(conn, code, version, body.code)
