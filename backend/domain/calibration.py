"""Maintain trusted training examples of manually checked tactile traces."""
from hashlib import sha256
import json

from pydantic import BaseModel, Field

from core.errors import DomainError
from domain.exhibits import Ref


FEATURES = ("median_dwell", "p90_drift", "mean_retries", "dwell_range")


class ExampleInput(BaseModel):
    code: Ref
    median_dwell: float = Field(ge=150, le=3500)
    p90_drift: float = Field(ge=0, le=25)
    mean_retries: float = Field(ge=0, le=10)
    dwell_range: float = Field(ge=0, le=3350)


def add(conn, body):
    return conn.execute(
        "INSERT INTO reference_trace_examples (code,median_dwell,p90_drift,mean_retries,dwell_range) "
        "VALUES (%s,%s,%s,%s,%s) RETURNING *",
        (body.code, *(getattr(body, key) for key in FEATURES)),
    ).fetchone()


def snapshot(conn):
    refs = conn.execute("SELECT * FROM reference_trace_examples ORDER BY code").fetchall()
    if len(refs) < 12:
        raise DomainError(409, "At least twelve approved reference readings are required")
    return refs, sha256(json.dumps(refs, sort_keys=True).encode()).hexdigest()
