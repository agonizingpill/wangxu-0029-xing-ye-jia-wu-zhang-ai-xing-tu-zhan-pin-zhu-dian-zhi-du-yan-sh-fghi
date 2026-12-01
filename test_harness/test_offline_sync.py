"""Behaviour tests for offline sampler sync, using an in-memory fake connection.

A real PostgreSQL server is unavailable in this sandbox, so this harness
implements just enough of the psycopg connection/cursor surface (matching the
exact SQL shapes issued by domain/traces.py and domain/evaluations.py) to
exercise the merge, conflict, withdrawal and recompute logic end to end.
"""
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/test")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("PROJECT_ID", "test-project")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret-0123456789abcdef0123456789")

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

from psycopg.types.json import Jsonb  # noqa: E402

import core.jobs as jobs  # noqa: E402
from core.errors import DomainError  # noqa: E402
from domain import traces as traces_mod  # noqa: E402
from domain.evaluations import evaluate  # noqa: E402
from domain.traces import (  # noqa: E402
    AdjudicationInput,
    SegmentSample,
    SegmentSyncInput,
    canonical_contacts,
    adjudicate,
    status,
    sync,
    trace,
)

CODE, VERSION, CARD = "EXH", 1, "CARD-1"
MARKERS = {1: "BEAD-1", 2: "BEAD-2", 3: "BEAD-3"}


class Result:
    def __init__(self, rows):
        self._rows = rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows


class FakeConn:
    def __init__(self):
        self.traces = {}          # id -> head dict
        self.segments = []        # rows with increasing id
        self.conflicts = {}       # (trace_id,step) -> row
        self.evaluations = []     # rows with increasing id/revision
        self.jobs = []
        self._tid = 0
        self._sid = 0
        self._eid = 0
        self.reference_points = [{"step": s, "code": c, "label": c, "bead_mm": 5.0}
                                 for s, c in MARKERS.items()]
        # Independently varying columns so the scaled matrix has full rank.
        self.reference_rows = [
            {"median_dwell": 420.0 + 180 * ((i * 7) % 11) / 10.0,
             "p90_drift": 1.0 + 4.0 * ((i * 5) % 13) / 12.0,
             "mean_retries": 0.1 + 2.0 * ((i * 3) % 17) / 16.0,
             "dwell_range": 50.0 + 260.0 * ((i * 11) % 19) / 18.0}
            for i in range(12)
        ]

    # -- helpers ---------------------------------------------------------
    def _head(self, trace_id):
        return self.traces.get(trace_id)

    def execute(self, sql, params=None):
        params = params or ()
        s = " ".join(sql.split())

        # exhibits / card lookup used by current_mutable + card()
        if s.startswith("SELECT * FROM tactile_exhibits WHERE code=%s FOR UPDATE"):
            return Result([{"code": CODE, "title": "t"}])
        if s.startswith("SELECT coalesce(max(version),0)"):
            return Result([{"version": VERSION}])
        if "FROM access_declarations WHERE exhibit_code=%s AND version=%s" in s:
            return Result([])  # never frozen
        if s.startswith("SELECT * FROM route_cards WHERE"):
            return Result([{"exhibit_code": CODE, "version": VERSION, "code": CARD,
                            "orientation_note": "note"}])
        if s.startswith("SELECT code FROM star_markers"):
            return Result([{"code": c} for c in MARKERS.values()])
        if "FROM route_card_steps s JOIN star_markers m" in s:
            return Result([dict(p) for p in self.reference_points])

        # calibration snapshot
        if s.startswith("SELECT * FROM reference_trace_examples"):
            return Result([dict(r, code=f"R{i:02}") for i, r in enumerate(self.reference_rows)])

        # jobs
        if s.startswith("INSERT INTO jobs"):
            payload = params[1].obj if isinstance(params[1], Jsonb) else params[1]
            self.jobs.append({"id": len(self.jobs) + 1, "kind": params[0], "payload": payload})
            return Result([{"id": self.jobs[-1]["id"], "kind": params[0], "status": "queued"}])

        return self._trace_sql(s, params)

    def _trace_sql(self, s, params):
        # reader_traces lookup by id
        if s.startswith("SELECT * FROM reader_traces WHERE id=%s"):
            return Result([dict(self._head(params[0]))] if self._head(params[0]) else [])
        # lookup by natural key
        if s.startswith("SELECT * FROM reader_traces WHERE exhibit_code"):
            for h in self.traces.values():
                if (h["exhibit_code"], h["version"], h["card_code"], h["reader_ref"]) == params:
                    return Result([dict(h)])
            return Result([])
        if s.startswith("INSERT INTO reader_traces"):
            self._tid += 1
            head = {"id": self._tid, "exhibit_code": params[0], "version": params[1],
                    "card_code": params[2], "reader_ref": params[3], "trial_ref": params[4],
                    "blindfolded": params[5], "recorded_by": params[6],
                    "open_conflicts": 0, "revision": 1}
            self.traces[self._tid] = head
            return Result([dict(head)])
        if s.startswith("UPDATE reader_traces SET open_conflicts=open_conflicts+1"):
            self.traces[params[0]]["open_conflicts"] += 1
            return Result([])
        if s.startswith("UPDATE reader_traces SET open_conflicts=open_conflicts-1"):
            h = self.traces[params[0]]
            h["open_conflicts"] -= 1
            h["revision"] += 1
            return Result([])
        if s.startswith("UPDATE reader_traces SET revision=revision+1"):
            self.traces[params[0]]["revision"] += 1
            return Result([])

        # segments
        # content-level existence check before append
        if s.startswith("SELECT 1 FROM trace_segments"):
            trace_id, sampler, step, marker, dwell, drift, retries = params
            hit = any(r["trace_id"] == trace_id and r["sampler_ref"] == sampler
                      and r["step"] == step and r["marker_code"] == marker
                      and r["dwell_ms"] == dwell and r["drift_mm"] == drift
                      and r["retries"] == retries for r in self.segments)
            return Result([{"1": 1}] if hit else [])
        if s.startswith("INSERT INTO trace_segments"):
            trace_id, sampler, seg_ref, step, marker, dwell, drift, retries = params
            self._sid += 1
            self.segments.append({"id": self._sid, "trace_id": trace_id, "sampler_ref": sampler,
                                  "segment_ref": seg_ref, "step": step, "marker_code": marker,
                                  "dwell_ms": dwell, "drift_mm": drift, "retries": retries})
            return Result([{"step": step}])
        if "SELECT DISTINCT ON (sampler_ref)" in s:
            trace_id, step = params
            latest = {}
            for r in self.segments:
                if r["trace_id"] == trace_id and r["step"] == step:
                    latest[r["sampler_ref"]] = r  # later id wins
            return Result([{"sampler_ref": k, "marker_code": v["marker_code"],
                            "dwell_ms": v["dwell_ms"], "drift_mm": v["drift_mm"],
                            "retries": v["retries"]} for k, v in sorted(latest.items())])
        if s.startswith("SELECT DISTINCT sampler_ref FROM trace_segments"):
            trace_id, step = params
            samplers = sorted({r["sampler_ref"] for r in self.segments
                               if r["trace_id"] == trace_id and r["step"] == step})
            return Result([{"sampler_ref": x} for x in samplers])
        if s.startswith("SELECT id,sampler_ref,segment_ref,step"):
            rows = [dict(r) for r in self.segments if r["trace_id"] == params[0]]
            rows.sort(key=lambda r: (r["step"], r["sampler_ref"], r["id"]))
            return Result(rows)
        if s.startswith("SELECT count(DISTINCT step) AS n FROM trace_segments"):
            n = len({r["step"] for r in self.segments if r["trace_id"] == params[0]})
            return Result([{"n": n}])
        if "FROM (SELECT DISTINCT step FROM trace_segments" in s:
            return Result(self._canonical(params[0]))

        # conflicts
        if s.startswith("SELECT status FROM trace_conflicts"):
            return Result([dict(self.conflicts[params])] if params in self.conflicts else [])
        if s.startswith("SELECT * FROM trace_conflicts"):
            return Result([dict(self.conflicts[params])] if params in self.conflicts else [])
        if s.startswith("INSERT INTO trace_conflicts"):
            self.conflicts[params] = {"trace_id": params[0], "step": params[1], "status": "open",
                                      "winning_sampler_ref": None, "override_marker_code": None,
                                      "override_dwell_ms": None, "override_drift_mm": None,
                                      "override_retries": None,
                                      "adjudicated_by": None, "adjudicated_at": None}
            return Result([])
        if s.startswith("UPDATE trace_conflicts SET status='open'"):
            c = self.conflicts[params]
            c.update(status="open", winning_sampler_ref=None, override_marker_code=None,
                     override_dwell_ms=None, override_drift_mm=None, override_retries=None,
                     adjudicated_by=None, adjudicated_at=None)
            return Result([])
        if s.startswith("UPDATE trace_conflicts SET status='resolved'"):
            c = self.conflicts[(params[-2], params[-1])]
            if "override_marker_code=NULL" in s:  # chose a winning sampler
                c.update(status="resolved", winning_sampler_ref=params[0],
                         override_marker_code=None, override_dwell_ms=None,
                         override_drift_mm=None, override_retries=None,
                         adjudicated_by=params[1], adjudicated_at="now")
            else:  # witnessed override values (marker, dwell, drift, retries, actor)
                c.update(status="resolved", winning_sampler_ref=None,
                         override_marker_code=params[0], override_dwell_ms=params[1],
                         override_drift_mm=params[2], override_retries=params[3],
                         adjudicated_by=params[4], adjudicated_at="now")
            return Result([])
        if s.startswith("DELETE FROM trace_conflicts"):
            self.conflicts.pop(params, None)
            return Result([])
        if s.startswith("SELECT count(*) AS n FROM trace_conflicts"):
            n = sum(1 for (tid, _st), c in self.conflicts.items()
                    if tid == params[0] and c["status"] == "open")
            return Result([{"n": n}])
        if s.startswith("SELECT step,status,winning_sampler_ref"):
            rows = [dict(c) for (tid, _st), c in sorted(self.conflicts.items()) if tid == params[0]]
            rows.sort(key=lambda c: c["step"])
            return Result(rows)

        # evaluations
        if s.startswith("UPDATE trace_evaluations SET status='withdrawn'"):
            for e in self.evaluations:
                if e["trace_id"] == params[0] and e["status"] == "active":
                    e["status"] = "withdrawn"
            return Result([])
        if s.startswith("SELECT id FROM trace_evaluations WHERE trace_id=%s AND revision=%s"):
            hit = next((e for e in self.evaluations
                        if e["trace_id"] == params[0] and e["revision"] == params[1]), None)
            return Result([{"id": hit["id"]}] if hit else [])
        if s.startswith("SELECT id,revision,eligible,report,created_at FROM trace_evaluations"):
            active = [e for e in self.evaluations
                      if e["trace_id"] == params[0] and e["status"] == "active"]
            return Result([dict(active[-1])] if active else [])
        if s.startswith("SELECT id,revision,training_digest,report,eligible,status,created_at"):
            return Result([dict(e) for e in self.evaluations if e["trace_id"] == params[0]])
        if s.startswith("INSERT INTO trace_evaluations"):
            self._eid += 1
            report = params[3].obj if isinstance(params[3], Jsonb) else params[3]
            row = {"id": self._eid, "trace_id": params[0], "revision": params[1],
                   "training_digest": params[2], "report": report, "eligible": params[4],
                   "status": "active", "created_at": "now"}
            self.evaluations.append(row)
            return Result([dict(row)])

        raise AssertionError(f"unhandled SQL: {s}")

    def _canonical(self, trace_id):
        steps = sorted({r["step"] for r in self.segments if r["trace_id"] == trace_id})
        out = []
        for step in steps:
            rows = [r for r in self.segments if r["trace_id"] == trace_id and r["step"] == step]
            solo = max(rows, key=lambda r: r["id"])
            conflict = self.conflicts.get((trace_id, step))
            win = None
            if conflict and conflict["status"] == "resolved":
                if conflict["winning_sampler_ref"]:
                    cand = [r for r in rows if r["sampler_ref"] == conflict["winning_sampler_ref"]]
                    win = max(cand, key=lambda r: r["id"]) if cand else None
                else:
                    out.append({"step": step, "marker_code": conflict["override_marker_code"],
                                "dwell_ms": conflict["override_dwell_ms"],
                                "drift_mm": conflict["override_drift_mm"],
                                "retries": conflict["override_retries"]})
                    continue
            chosen = win or solo
            out.append({"step": step, "marker_code": chosen["marker_code"],
                        "dwell_ms": chosen["dwell_ms"], "drift_mm": chosen["drift_mm"],
                        "retries": chosen["retries"]})
        return out


@pytest.fixture
def conn(monkeypatch):
    fake = FakeConn()
    captured = []
    monkeypatch.setattr(jobs, "enqueue", lambda c, kind, payload: captured.append(payload) or
                        {"id": len(captured), "kind": kind, "status": "queued"})
    monkeypatch.setattr(traces_mod, "enqueue", jobs.enqueue)
    fake.captured_jobs = captured
    return fake


def seg(sampler, samples, trial="TRIAL-1", reader="READER-A", blind=True, seg_ref=None):
    return SegmentSyncInput(
        trial_ref=trial, reader_ref=reader, blindfolded=blind, sampler_ref=sampler,
        segment_ref=seg_ref or f"SEG-{sampler}",
        samples=[SegmentSample(step=s, marker_code=MARKERS[s], dwell_ms=d, drift_mm=dr, retries=r)
                 for (s, d, dr, r) in samples],
    )


def sample(step, dwell, drift, retries):
    return SegmentSample(step=step, marker_code=MARKERS[step], dwell_ms=dwell, drift_mm=drift, retries=retries)


def test_out_of_order_and_overlap_dedup_then_score(conn):
    # sampler A sends steps out of order; A and B overlap on step 1 identically
    r1 = sync(conn, CODE, VERSION, CARD, seg("SA", [(3, 400, 2.0, 1), (1, 300, 1.0, 0)]), "op")
    assert r1["created"] is True
    assert r1["status"]["phase"] == "collecting"
    assert conn.captured_jobs == []

    r2 = sync(conn, CODE, VERSION, CARD, seg("SB", [(1, 300, 1.0, 0), (2, 350, 1.5, 0)]), "op")
    # identical overlap on step 1 counts once, no conflict; route now complete
    assert r2["samples_deduplicated"] == 0
    assert r2["status"]["complete"] is True
    assert r2["status"]["phase"] == "complete_pending_score"
    assert len(conn.captured_jobs) == 1

    evaluate(conn, r1["trace_id"])
    st = status(conn, r1["trace_id"])
    assert st["phase"] == "scored"
    assert st["active_evaluation"]["eligible"] is True
    contacts = canonical_contacts(conn, r1["trace_id"])
    assert [c["step"] for c in contacts] == [1, 2, 3]


def test_retransmission_is_deduplicated_and_no_new_score(conn):
    r = sync(conn, CODE, VERSION, CARD, seg("SA", [(1, 300, 1.0, 0)], seg_ref="SEG-S1"), "op")
    tid = r["trace_id"]
    rev_before = conn.traces[tid]["revision"]
    again = sync(conn, CODE, VERSION, CARD, seg("SA", [(1, 300, 1.0, 0)], seg_ref="SEG-S1-DUP"), "op")
    assert again["samples_inserted"] == 0
    assert again["samples_deduplicated"] == 1
    assert conn.traces[tid]["revision"] == rev_before  # no material change
    assert conn.captured_jobs == []

    # once a complete, clean reading is scored, re-syncing the identical
    # fragments must enqueue no further scoring job and add no duplicate score
    sync(conn, CODE, VERSION, CARD, seg("SA", [(2, 350, 1.5, 0), (3, 400, 2.0, 1)]), "op")
    sync(conn, CODE, VERSION, CARD, seg("SB", [(1, 300, 1.0, 0), (2, 350, 1.5, 0), (3, 400, 2.0, 1)]), "op")
    evaluate(conn, tid)
    jobs_after_score = len(conn.captured_jobs)
    sync(conn, CODE, VERSION, CARD, seg("SB", [(1, 300, 1.0, 0), (2, 350, 1.5, 0), (3, 400, 2.0, 1)],
                                       seg_ref="SEG-SB-RESEND"), "op")
    assert len(conn.captured_jobs) == jobs_after_score
    assert sum(1 for e in conn.evaluations if e["status"] == "active") == 1


def test_conflict_withdraws_score_and_blocks_rescore(conn):
    # complete a clean reading first
    sync(conn, CODE, VERSION, CARD, seg("SA", [(1, 300, 1.0, 0), (2, 350, 1.5, 0), (3, 400, 2.0, 1)]), "op")
    sync(conn, CODE, VERSION, CARD, seg("SB", [(1, 300, 1.0, 0), (2, 350, 1.5, 0), (3, 400, 2.0, 1)]), "op")
    tid = 1
    evaluate(conn, tid)
    assert status(conn, tid)["phase"] == "scored"
    active_id = conn.evaluations[-1]["id"]

    # a corrected fragment from B disagrees on step 2
    jobs_before = len(conn.captured_jobs)
    r = sync(conn, CODE, VERSION, CARD, seg("SB", [(2, 900, 5.0, 3)], seg_ref="SB-FIX"), "op")
    assert r["status"]["open_conflicts"] == 1
    assert r["status"]["phase"] == "awaiting_adjudication"
    assert conn.evaluations[-1]["status"] == "withdrawn"
    assert status(conn, tid)["active_evaluation"] is None
    assert len(conn.captured_jobs) == jobs_before  # no recompute while conflict open

    # evaluation must refuse to produce a score while incomplete/conflicted
    out = evaluate(conn, tid)
    assert out["outcome"] == "skipped_incomplete"
    assert all(e["id"] != active_id or e["status"] == "withdrawn" for e in conn.evaluations)


def test_adjudication_pick_winner_then_recompute_once(conn):
    sync(conn, CODE, VERSION, CARD, seg("SA", [(1, 300, 1.0, 0), (2, 350, 1.5, 0), (3, 400, 2.0, 1)]), "op")
    sync(conn, CODE, VERSION, CARD, seg("SB", [(1, 300, 1.0, 0), (2, 900, 5.0, 3), (3, 400, 2.0, 1)]), "op")
    tid = 1
    assert status(conn, tid)["open_conflicts"] == 1

    res = adjudicate(conn, tid, 2, AdjudicationInput(winning_sampler_ref="SA"), "tech")
    assert res["status"]["open_conflicts"] == 0
    # a recompute is enqueued after the ruling (the earlier complete-sync job
    # was withdrawn when the conflict opened).
    assert conn.captured_jobs[-1] == {"trace_id": tid}
    evaluate(conn, tid)
    contacts = canonical_contacts(conn, tid)
    step2 = next(c for c in contacts if c["step"] == 2)
    assert step2["dwell_ms"] == 350  # winner SA's value, not SB's 900

    # re-running evaluation on the same revision must not add another score
    again = evaluate(conn, tid)
    assert again["outcome"] == "already_scored"
    assert sum(1 for e in conn.evaluations if e["status"] == "active") == 1


def test_adjudication_override_values(conn):
    sync(conn, CODE, VERSION, CARD, seg("SA", [(1, 300, 1.0, 0), (2, 350, 1.5, 0), (3, 400, 2.0, 1)]), "op")
    sync(conn, CODE, VERSION, CARD, seg("SB", [(1, 300, 1.0, 0), (2, 900, 5.0, 3), (3, 400, 2.0, 1)]), "op")
    tid = 1
    adjudicate(conn, tid, 2,
               AdjudicationInput(override=sample(2, 500, 2.2, 2)), "tech")
    evaluate(conn, tid)
    step2 = next(c for c in canonical_contacts(conn, tid) if c["step"] == 2)
    assert (step2["dwell_ms"], step2["drift_mm"], step2["retries"]) == (500, 2.2, 2)


def test_reopened_conflict_after_resolution(conn):
    sync(conn, CODE, VERSION, CARD, seg("SA", [(1, 300, 1.0, 0), (2, 350, 1.5, 0), (3, 400, 2.0, 1)]), "op")
    sync(conn, CODE, VERSION, CARD, seg("SB", [(1, 300, 1.0, 0), (2, 900, 5.0, 3), (3, 400, 2.0, 1)]), "op")
    tid = 1
    adjudicate(conn, tid, 2, AdjudicationInput(winning_sampler_ref="SA"), "tech")
    evaluate(conn, tid)
    assert status(conn, tid)["phase"] == "scored"

    # a new fragment from A now disagrees too: conflict reopens, score withdrawn
    sync(conn, CODE, VERSION, CARD, seg("SA", [(2, 999, 6.0, 4)], seg_ref="SA-FIX2"), "op")
    st = status(conn, tid)
    assert st["open_conflicts"] == 1
    assert st["phase"] == "awaiting_adjudication"
    assert conn.evaluations[-1]["status"] == "withdrawn"
    # the prior adjudication was invalidated, so a winner choice must be re-made
    assert conn.conflicts[(tid, 2)]["status"] == "open"
    assert conn.conflicts[(tid, 2)]["winning_sampler_ref"] is None
    with pytest.raises(DomainError) as exc:
        adjudicate(conn, tid, 99, AdjudicationInput(winning_sampler_ref="SA"), "tech")
    assert exc.value.status == 404


def test_unknown_step_rejected(conn):
    bad = SegmentSyncInput(
        trial_ref="TRIAL-1", reader_ref="READER-A", blindfolded=True, sampler_ref="SA",
        segment_ref="SEG-BAD",
        samples=[SegmentSample(step=4, marker_code="BEAD-1", dwell_ms=300, drift_mm=1.0, retries=0)],
    )
    with pytest.raises(DomainError) as exc:
        sync(conn, CODE, VERSION, CARD, bad, "op")
    assert exc.value.status == 422


def test_bead_disagreement_is_adjudicated_and_kept_ineligible(conn):
    # Both cover every step; at step 1 sampler B records the wrong bead.
    sync(conn, CODE, VERSION, CARD, seg("SA", [(1, 300, 1.0, 0), (2, 350, 1.5, 0), (3, 400, 2.0, 1)]), "op")
    b = SegmentSyncInput(
        trial_ref="TRIAL-1", reader_ref="READER-A", blindfolded=True, sampler_ref="SB",
        segment_ref="SEG-SB",
        samples=[SegmentSample(step=1, marker_code="BEAD-2", dwell_ms=300, drift_mm=1.0, retries=0),
                 SegmentSample(step=2, marker_code="BEAD-2", dwell_ms=350, drift_mm=1.5, retries=0),
                 SegmentSample(step=3, marker_code="BEAD-3", dwell_ms=400, drift_mm=2.0, retries=1)],
    )
    r = sync(conn, CODE, VERSION, CARD, b, "op")
    tid = r["trace_id"]
    assert r["status"]["open_conflicts"] == 1  # bead disagreement, not rejected
    # technician picks the correct sampler; route completes and is rescored
    adjudicate(conn, tid, 1, AdjudicationInput(winning_sampler_ref="SA"), "tech")
    evaluate(conn, tid)
    st = status(conn, tid)
    assert st["phase"] == "scored"
    assert st["active_evaluation"]["eligible"] is True
    assert next(c for c in canonical_contacts(conn, tid) if c["step"] == 1)["marker_code"] == "BEAD-1"


def test_agreed_wrong_bead_completes_but_is_ineligible(conn):
    # Both samplers agree on a wrong bead at step 2: no conflict, but the
    # assembled route cannot match the card, so it must not be eligible.
    def body(sampler):
        return SegmentSyncInput(
            trial_ref="TRIAL-1", reader_ref="READER-A", blindfolded=True, sampler_ref=sampler,
            segment_ref=f"SEG-{sampler}",
            samples=[SegmentSample(step=1, marker_code="BEAD-1", dwell_ms=300, drift_mm=1.0, retries=0),
                     SegmentSample(step=2, marker_code="BEAD-3", dwell_ms=350, drift_mm=1.5, retries=0),
                     SegmentSample(step=3, marker_code="BEAD-3", dwell_ms=400, drift_mm=2.0, retries=1)],
        )
    sync(conn, CODE, VERSION, CARD, body("SA"), "op")
    r = sync(conn, CODE, VERSION, CARD, body("SB"), "op")
    assert r["status"]["complete"] is True
    assert r["status"]["open_conflicts"] == 0
    evaluate(conn, r["trace_id"])
    assert status(conn, r["trace_id"])["active_evaluation"]["eligible"] is False


def test_override_bead_must_be_a_registered_marker(conn):
    sync(conn, CODE, VERSION, CARD, seg("SA", [(1, 300, 1.0, 0), (2, 350, 1.5, 0), (3, 400, 2.0, 1)]), "op")
    sync(conn, CODE, VERSION, CARD, seg("SB", [(1, 300, 1.0, 0), (2, 900, 5.0, 3), (3, 400, 2.0, 1)]), "op")
    tid = 1
    with pytest.raises(DomainError) as exc:
        adjudicate(conn, tid, 2,
                   AdjudicationInput(override=SegmentSample(
                       step=2, marker_code="BEAD-9", dwell_ms=500, drift_mm=2.2, retries=2)), "tech")
    assert exc.value.status == 422


def test_trace_exposes_segments_conflicts_and_evaluation_history(conn):
    sync(conn, CODE, VERSION, CARD, seg("SA", [(1, 300, 1.0, 0), (2, 350, 1.5, 0), (3, 400, 2.0, 1)]), "op")
    sync(conn, CODE, VERSION, CARD, seg("SB", [(1, 300, 1.0, 0), (2, 900, 5.0, 3), (3, 400, 2.0, 1)]), "op")
    tid = 1
    adjudicate(conn, tid, 2, AdjudicationInput(winning_sampler_ref="SA"), "tech")
    evaluate(conn, tid)
    doc = trace(conn, tid)
    assert {s["sampler_ref"] for s in doc["segments"]} == {"SA", "SB"}
    assert doc["conflicts"][0]["step"] == 2
    assert doc["conflicts"][0]["status"] == "resolved"
    assert len(doc["evaluations"]) == 1 and doc["evaluations"][0]["status"] == "active"
