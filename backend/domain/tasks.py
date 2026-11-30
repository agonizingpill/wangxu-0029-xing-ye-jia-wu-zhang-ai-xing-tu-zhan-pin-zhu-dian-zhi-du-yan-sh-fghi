"""Run durable tactile signal assessment tasks."""
from core.errors import DomainError
from domain.evaluations import evaluate


def run(conn, kind, payload):
    if kind == "score_tactile_path":
        return evaluate(conn, payload["trace_id"])
    raise DomainError(422, "Unknown tactile evaluation task")
