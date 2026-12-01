"""Offline sampler fragments for one blinded reading, assembled by step number.

Two samplers capture the same blind reading while disconnected and push their
fragments after reconnecting. Fragments may arrive out of order and overlap.
They are merged by the original step number; an identical sample for the same
step from the two samplers counts once, while a bead or reading mismatch opens
a conflict that a witnessing technician must adjudicate before scoring.
"""
from typing import Annotated

from pydantic import BaseModel, Field

from core.errors import DomainError
from core.jobs import enqueue
from domain.cards import card
from domain.exhibits import Ref, current_mutable

SamplerRef = Annotated[str, Field(min_length=2, max_length=40, pattern=r"^[A-Za-z0-9-]+$")]


class SegmentSample(BaseModel):
    step: int = Field(ge=1, le=64)
    marker_code: Ref
    dwell_ms: int = Field(ge=150, le=3500)
    drift_mm: float = Field(ge=0, le=25)
    retries: int = Field(ge=0, le=10)


class SegmentSyncInput(BaseModel):
    trial_ref: Ref
    reader_ref: Ref
    blindfolded: bool
    sampler_ref: SamplerRef
    segment_ref: Ref
    samples: list[SegmentSample] = Field(min_length=1, max_length=18)


class AdjudicationInput(BaseModel):
    # Pick one sampler's recorded sample, or supply a witnessed override value.
    winning_sampler_ref: SamplerRef | None = None
    override: SegmentSample | None = None


def _trace(conn, trace_id, *, lock=False):
    row = conn.execute(
        "SELECT * FROM reader_traces WHERE id=%s" + (" FOR UPDATE" if lock else ""), (trace_id,),
    ).fetchone()
    if row is None:
        raise DomainError(404, "Tactile reader trace not found")
    return row


def _conflicting(samples) -> bool:
    """Two distinct samplers disagree on the bead or on any reading."""
    if len({row["sampler_ref"] for row in samples}) < 2:
        return False
    keys = {(row["marker_code"], row["dwell_ms"], row["drift_mm"], row["retries"]) for row in samples}
    return len(keys) > 1


def _version_markers(conn, code, version):
    return {row["code"] for row in conn.execute(
        "SELECT code FROM star_markers WHERE exhibit_code=%s AND version=%s", (code, version),
    ).fetchall()}


def _refresh_conflict(conn, trace_id, step, revision_bump):
    samples = conn.execute(
        "SELECT DISTINCT ON (sampler_ref) sampler_ref,marker_code,dwell_ms,drift_mm,retries "
        "FROM trace_segments WHERE trace_id=%s AND step=%s ORDER BY sampler_ref,id DESC",
        (trace_id, step),
    ).fetchall()
    existing = conn.execute(
        "SELECT status FROM trace_conflicts WHERE trace_id=%s AND step=%s FOR UPDATE", (trace_id, step),
    ).fetchone()
    if _conflicting(samples):
        if existing is None:
            conn.execute(
                "INSERT INTO trace_conflicts (trace_id,step,status) VALUES (%s,%s,'open')", (trace_id, step),
            )
            conn.execute("UPDATE reader_traces SET open_conflicts=open_conflicts+1 WHERE id=%s", (trace_id,))
            revision_bump[0] = True
        elif existing["status"] == "resolved":
            # A fresh disagreement reopens the step and invalidates the verdict.
            conn.execute(
                "UPDATE trace_conflicts SET status='open', winning_sampler_ref=NULL, "
                "override_marker_code=NULL, override_dwell_ms=NULL, override_drift_mm=NULL, "
                "override_retries=NULL, adjudicated_by=NULL, adjudicated_at=NULL "
                "WHERE trace_id=%s AND step=%s",
                (trace_id, step),
            )
            conn.execute("UPDATE reader_traces SET open_conflicts=open_conflicts+1 WHERE id=%s", (trace_id,))
            revision_bump[0] = True
    elif existing is not None:
        # The disagreement cleared itself (matching overlap); the row no longer
        # represents a live conflict, so drop it and release the hold.
        conn.execute("DELETE FROM trace_conflicts WHERE trace_id=%s AND step=%s", (trace_id, step))
        if existing["status"] == "open":
            conn.execute("UPDATE reader_traces SET open_conflicts=open_conflicts-1 WHERE id=%s", (trace_id,))
        revision_bump[0] = True


def _withdraw_active(conn, trace_id):
    """Remove any score that must not be relied on while new conflicts exist."""
    conn.execute(
        "UPDATE trace_evaluations SET status='withdrawn' WHERE trace_id=%s AND status='active'", (trace_id,),
    )


def sync(conn, code, version, card_code, body, actor):
    current_mutable(conn, code, version)
    reference = card(conn, code, version, card_code)
    valid_steps = {point["step"]: point["code"] for point in reference["points"]}
    # Only the original step number is validated at intake. A bead that does not
    # match the card is retained as evidence: if the two samplers disagree it is
    # adjudicated, and even an agreed wrong bead keeps the route ineligible at
    # scoring time rather than being silently rejected here.
    for sample in body.samples:
        if sample.step not in valid_steps:
            raise DomainError(422, f"Step {sample.step} is not part of reference card {card_code}")

    head = conn.execute(
        "SELECT * FROM reader_traces WHERE exhibit_code=%s AND version=%s AND card_code=%s AND reader_ref=%s FOR UPDATE",
        (code, version, card_code, body.reader_ref),
    ).fetchone()
    created = False
    if head is None:
        head = conn.execute(
            "INSERT INTO reader_traces (exhibit_code,version,card_code,reader_ref,trial_ref,blindfolded,recorded_by) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *",
            (code, version, card_code, body.reader_ref, body.trial_ref, body.blindfolded, actor),
        ).fetchone()
        created = True
    elif head["trial_ref"] != body.trial_ref or head["blindfolded"] != body.blindfolded:
        raise DomainError(409, "This reader already has a reading under a different trial or blindfold record")
    trace_id = head["id"]

    inserted, duplicated = 0, 0
    touched_steps = set()
    for sample in body.samples:
        # "The same sample for the same step counts once": dedup on the full
        # reading content, not merely on (sampler, step). A retransmitted copy
        # is skipped; a changed reading is appended and feeds conflict checks.
        already = conn.execute(
            "SELECT 1 FROM trace_segments WHERE trace_id=%s AND sampler_ref=%s AND step=%s "
            "AND marker_code=%s AND dwell_ms=%s AND drift_mm=%s AND retries=%s LIMIT 1",
            (trace_id, body.sampler_ref, sample.step, sample.marker_code,
             sample.dwell_ms, sample.drift_mm, sample.retries),
        ).fetchone()
        if already is not None:
            duplicated += 1
            touched_steps.add(sample.step)
            continue
        conn.execute(
            "INSERT INTO trace_segments "
            "(trace_id,sampler_ref,segment_ref,step,marker_code,dwell_ms,drift_mm,retries) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (trace_id, body.sampler_ref, body.segment_ref, sample.step, sample.marker_code,
             sample.dwell_ms, sample.drift_mm, sample.retries),
        )
        inserted += 1
        touched_steps.add(sample.step)

    bumped = [False]
    for step in touched_steps:
        _refresh_conflict(conn, trace_id, step, bumped)

    head = _trace(conn, trace_id, lock=True)
    # A material change (a new fragment, a new conflict, a cleared conflict)
    # starts a new revision and may rescore; a pure retransmission does neither.
    material = created or inserted > 0 or bumped[0]
    if material:
        conn.execute("UPDATE reader_traces SET revision=revision+1 WHERE id=%s", (trace_id,))
    if head["open_conflicts"] > 0:
        # New (or reopened) conflicts pull any active score; it cannot be hung
        # back on until every conflict is adjudicated and the route is complete.
        _withdraw_active(conn, trace_id)
        job = None
    else:
        job = None
        present = conn.execute(
            "SELECT count(DISTINCT step) AS n FROM trace_segments WHERE trace_id=%s", (trace_id,),
        ).fetchone()["n"]
        if material and present == len(valid_steps):
            # Complete and conflict-free after a real change: recompute the whole
            # trajectory under the same scoring rules. Retries add no trial or score.
            job = enqueue(conn, "score_tactile_path", {"trace_id": trace_id})

    return {"trace_id": trace_id, "created": created, "samples_inserted": inserted,
            "samples_deduplicated": duplicated, "status": status(conn, trace_id), "job": job}


def adjudicate(conn, trace_id, step, body, actor):
    # Lock the exhibit before the trace so every write path takes locks in the
    # same order (exhibit -> trace) and cannot deadlock with fragment sync.
    preliminary = _trace(conn, trace_id)
    current_mutable(conn, preliminary["exhibit_code"], preliminary["version"])
    head = _trace(conn, trace_id, lock=True)
    conflict = conn.execute(
        "SELECT * FROM trace_conflicts WHERE trace_id=%s AND step=%s FOR UPDATE", (trace_id, step),
    ).fetchone()
    if conflict is None:
        raise DomainError(404, "No open conflict at this step")
    if conflict["status"] != "open":
        raise DomainError(409, "This step conflict has already been adjudicated")

    samplers = [row["sampler_ref"] for row in conn.execute(
        "SELECT DISTINCT sampler_ref FROM trace_segments WHERE trace_id=%s AND step=%s", (trace_id, step),
    ).fetchall()]
    if body.override is not None:
        if body.override.step != step:
            raise DomainError(422, "Override step must match the adjudicated step")
        if body.override.marker_code not in _version_markers(conn, head["exhibit_code"], head["version"]):
            raise DomainError(422, "Override bead must be a registered marker of this exhibit version")
        conn.execute(
            "UPDATE trace_conflicts SET status='resolved', winning_sampler_ref=NULL, "
            "override_marker_code=%s, override_dwell_ms=%s, override_drift_mm=%s, override_retries=%s, "
            "adjudicated_by=%s, adjudicated_at=now() WHERE trace_id=%s AND step=%s",
            (body.override.marker_code, body.override.dwell_ms, body.override.drift_mm,
             body.override.retries, actor, trace_id, step),
        )
    else:
        if body.winning_sampler_ref is None:
            raise DomainError(422, "Choose a winning sampler or provide a witnessed override")
        if body.winning_sampler_ref not in samplers:
            raise DomainError(404, "That sampler has no sample at this step")
        conn.execute(
            "UPDATE trace_conflicts SET status='resolved', winning_sampler_ref=%s, "
            "override_marker_code=NULL, override_dwell_ms=NULL, override_drift_mm=NULL, override_retries=NULL, "
            "adjudicated_by=%s, adjudicated_at=now() WHERE trace_id=%s AND step=%s",
            (body.winning_sampler_ref, actor, trace_id, step),
        )

    conn.execute("UPDATE reader_traces SET open_conflicts=open_conflicts-1, revision=revision+1 WHERE id=%s",
                 (trace_id,))
    remaining = _trace(conn, trace_id)["open_conflicts"]
    job = None
    if remaining == 0:
        present = conn.execute(
            "SELECT count(DISTINCT step) AS n FROM trace_segments WHERE trace_id=%s", (trace_id,),
        ).fetchone()["n"]
        reference = card(conn, head["exhibit_code"], head["version"], head["card_code"])
        if present == len(reference["points"]):
            job = enqueue(conn, "score_tactile_path", {"trace_id": trace_id})
    return {"trace_id": trace_id, "step": step, "status": status(conn, trace_id), "job": job}


def canonical_contacts(conn, trace_id):
    """Assemble the adjudicated, deduplicated reading ordered by original step.

    At every step the fallback sample is the newest fragment; a resolved
    conflict replaces it with either the winning sampler's fragment or the
    technician's witnessed override values.
    """
    return conn.execute(
        """
        SELECT s.step,
               coalesce(c.override_dwell_ms, win.dwell_ms, solo.dwell_ms) AS dwell_ms,
               coalesce(c.override_drift_mm, win.drift_mm, solo.drift_mm) AS drift_mm,
               coalesce(c.override_retries,  win.retries,  solo.retries)  AS retries,
               coalesce(c.override_marker_code, win.marker_code, solo.marker_code) AS marker_code
        FROM (SELECT DISTINCT step FROM trace_segments WHERE trace_id=%s) s
        CROSS JOIN LATERAL (
            SELECT marker_code, dwell_ms, drift_mm, retries
            FROM trace_segments WHERE trace_id=%s AND step=s.step
            ORDER BY id DESC LIMIT 1
        ) solo
        LEFT JOIN trace_conflicts c ON c.trace_id=%s AND c.step=s.step AND c.status='resolved'
        LEFT JOIN LATERAL (
            SELECT ts.marker_code, ts.dwell_ms, ts.drift_mm, ts.retries
            FROM trace_segments ts
            WHERE ts.trace_id=%s AND ts.step=s.step AND ts.sampler_ref=c.winning_sampler_ref
            ORDER BY ts.id DESC LIMIT 1
        ) win ON true
        ORDER BY s.step
        """,
        (trace_id, trace_id, trace_id, trace_id),
    ).fetchall()


def trace(conn, trace_id):
    head = _trace(conn, trace_id)
    segments = conn.execute(
        "SELECT id,sampler_ref,segment_ref,step,marker_code,dwell_ms,drift_mm,retries,received_at "
        "FROM trace_segments WHERE trace_id=%s ORDER BY step, sampler_ref, id", (trace_id,),
    ).fetchall()
    conflicts = conn.execute(
        "SELECT step,status,winning_sampler_ref,override_marker_code,override_dwell_ms,"
        "override_drift_mm,override_retries,adjudicated_by,adjudicated_at "
        "FROM trace_conflicts WHERE trace_id=%s ORDER BY step", (trace_id,),
    ).fetchall()
    evaluations = conn.execute(
        "SELECT id,revision,training_digest,report,eligible,status,created_at "
        "FROM trace_evaluations WHERE trace_id=%s ORDER BY id", (trace_id,),
    ).fetchall()
    return {**head, "segments": segments, "conflicts": conflicts, "evaluations": evaluations}


def status(conn, trace_id):
    head = _trace(conn, trace_id)
    reference = card(conn, head["exhibit_code"], head["version"], head["card_code"])
    expected = len(reference["points"])
    present = conn.execute(
        "SELECT count(DISTINCT step) AS n FROM trace_segments WHERE trace_id=%s", (trace_id,),
    ).fetchone()["n"]
    open_conflicts = conn.execute(
        "SELECT count(*) AS n FROM trace_conflicts WHERE trace_id=%s AND status='open'", (trace_id,),
    ).fetchone()["n"]
    active = conn.execute(
        "SELECT id,revision,eligible,report,created_at FROM trace_evaluations "
        "WHERE trace_id=%s AND status='active' ORDER BY id DESC LIMIT 1", (trace_id,),
    ).fetchone()
    complete = present == expected and open_conflicts == 0
    if open_conflicts:
        phase = "awaiting_adjudication"
    elif present < expected:
        phase = "collecting"
    elif active is None:
        phase = "complete_pending_score"
    else:
        phase = "scored"
    return {
        "trace_id": trace_id,
        "trial_ref": head["trial_ref"],
        "reader_ref": head["reader_ref"],
        "blindfolded": head["blindfolded"],
        "revision": head["revision"],
        "phase": phase,
        "steps_present": present,
        "steps_expected": expected,
        "complete": complete,
        "open_conflicts": open_conflicts,
        "active_evaluation": active,
    }
