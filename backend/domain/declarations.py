"""Freeze independent passing evidence for every card of a physical plate."""
from pydantic import BaseModel
from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain.exhibits import Ref, current_mutable


class DeclarationInput(BaseModel):
    declaration_ref: Ref


def declaration(conn, code, version):
    row = conn.execute(
        "SELECT * FROM access_declarations WHERE exhibit_code=%s AND version=%s", (code, version),
    ).fetchone()
    if row is None:
        raise DomainError(404, "No accessibility declaration for this version")
    return row


def certify(conn, code, version, body, actor):
    current_mutable(conn, code, version)
    rows = conn.execute(
        "SELECT c.code AS card, array_agg(t.id ORDER BY t.id) FILTER (WHERE s.eligible) AS passing "
        "FROM route_cards c LEFT JOIN reader_traces t "
        "ON (c.exhibit_code,c.version,c.code)=(t.exhibit_code,t.version,t.card_code) "
        "LEFT JOIN trace_evaluations s ON s.trace_id=t.id AND s.status='active' "
        "WHERE c.exhibit_code=%s AND c.version=%s GROUP BY c.code ORDER BY c.code", (code, version),
    ).fetchall()
    if not rows:
        raise DomainError(409, "The exhibit needs reference cards before declaration")
    for row in rows:
        if len(row["passing"] or []) < 2:
            raise DomainError(409, f"Card {row['card']} needs two independent complete blind readings")
    evidence = [{"card": row["card"], "trace_ids": row["passing"][:2]} for row in rows]
    conn.execute(
        "INSERT INTO access_declarations (exhibit_code,version,declaration_ref,route_evidence,issued_by) "
        "VALUES (%s,%s,%s,%s,%s)", (code, version, body.declaration_ref, Jsonb(evidence), actor),
    )
    return declaration(conn, code, version)
