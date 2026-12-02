"""Placement outreach: JD analysis -> academic filter -> resume matching -> approval -> invitation emails -> responses."""

from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone

import fitz
import pytest
from sqlalchemy import select

import app.campus.outreach as svc
from app.campus.jd_analysis import analyze_jd
from app.core.config import get_settings
from app.core.db import SessionLocal
from app.models.campus import AuditLog, DriveApplication, Notification
from app.models.candidate import Candidate
from app.models.outreach import OutreachCandidate
from app.models.user import StudentProfile
from app.services import resume_store
from app.services.notify import outbox
from tests.conftest import make_client

JD = """Junior Machine Learning Engineer at Nimbus Analytics
Location: Bengaluru

Eligibility
- B.E in CSE only
- CGPA >= 7.0
- No active backlogs

Responsibilities
- Build predictive machine learning models in Python and deploy them
Requirements
- Python, Machine Learning, SQL
Nice to have
- Docker"""
SOON = (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()


def _profile(uid: str, **kw) -> None:  # type: ignore[no-untyped-def]
    with SessionLocal() as db:
        p = db.scalars(select(StudentProfile).where(StudentProfile.user_id == uid)).one()
        for k, v in kw.items():
            setattr(p, k, v)
        db.commit()


def _candidate_id(uid: str) -> str:
    with SessionLocal() as db:
        return db.scalars(select(Candidate.id).where(Candidate.user_id == uid)).one()


def _encrypted_pdf() -> bytes:
    doc = fitz.open()
    doc.new_page().insert_text((72, 72), "Secret resume with Python and machine learning projects")
    return doc.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="user")


@pytest.fixture(scope="module")
def world(sample_pdfs):  # type: ignore[no-untyped-def]
    tpo, _ = make_client("tpo", institution_name="Outreach College")
    code = tpo.get("/tpo/institution").json()["invite_code"]
    people: dict[str, tuple] = {}
    spec = [  # key, resume, branch, cgpa
        ("asha", "uday_ml.pdf", "CSE", 8.5),       # eligible, resume processed
        ("ben", None, "CSE", 6.0),                 # CGPA below cutoff
        ("chitra", None, "ECE", 9.0),              # branch not allowed
        ("dev", None, "CSE", None),                # CGPA missing -> needs verification
        ("esha", None, "CSE", 8.0),                # eligible, no resume -> missing
        ("farid", "meera_data.pdf", "CSE", 8.2),   # stored file corrupted -> failed
        ("gita", "priya_fullstack.pdf", "CSE", 7.9),  # stored file password protected
        ("hari", "priya_fullstack.pdf", "CSE", 7.5),  # stored file unsupported format
    ]
    for key, pdf, branch, cgpa in spec:
        c, u = make_client("student", invite_code=code, consent=True)
        if pdf:
            r = c.post("/resume/upload", files={"file": (pdf, sample_pdfs[pdf].read_bytes(), "application/pdf")})
            assert r.status_code == 201, r.text
        _profile(u["id"], roll_no=key.upper(), branch=branch, batch_year=2026, cgpa=cgpa, active_backlogs=0)
        people[key] = (c, u)
    resume_store.save(_candidate_id(people["farid"][1]["id"]), b"%PDF-1.4 this is not a real pdf")
    resume_store.save(_candidate_id(people["gita"][1]["id"]), _encrypted_pdf())
    resume_store.save(_candidate_id(people["hari"][1]["id"]), b"GIF89a not a resume")
    body = {"company": "Nimbus Analytics", "role": "Junior ML Engineer", "jd_text": JD, "status": "open", "deadline": SOON,
            "rules": {"min_cgpa": 7.0, "allowed_branches": ["CSE"], "max_active_backlogs": 0}}
    drive = tpo.post("/tpo/drives", json=body).json()
    return tpo, people, drive


def _snapshot(people: dict) -> dict:  # type: ignore[type-arg]
    with SessionLocal() as db:
        out = {}
        for key, (_, u) in people.items():
            p = db.scalars(select(StudentProfile).where(StudentProfile.user_id == u["id"])).one()
            cands = db.scalars(select(Candidate).where(Candidate.user_id == u["id"])).all()
            out[key] = (
                (p.branch, p.batch_year, p.cgpa, p.active_backlogs, p.tenth_pct, p.twelfth_pct, p.roll_no),
                [(c.id, c.raw_text, sorted(s["name"] for s in c.skills), c.updated_at) for c in cands],
                [resume_store.load(c.id) for c in cands],
            )
        return out


# ----------------------------------------------------------------------------- JD analysis

def test_analyze_jd_extracts_only_what_is_stated() -> None:
    a = analyze_jd(JD + "\nLast date to apply: 15/12/2026\nMinimum 60% in 10th and 12th\n2027 batch")
    assert a["company"] == "Nimbus Analytics" and a["role"] == "Junior Machine Learning Engineer"
    assert a["location"] == "Bengaluru" and a["deadline"] == "2026-12-15"
    ac = a["academic"]
    assert ac["min_cgpa"] == 7.0 and ac["branches"] == ["CSE"] and ac["max_active_backlogs"] == 0
    assert ac["graduation_years"] == [2027] and ac["min_tenth"] == 60 and ac["min_twelfth"] == 60
    req = {s["name"] for s in a["skills"]["required"]}
    assert {"Python", "Machine Learning", "SQL"} <= req and "Docker" in {s["name"] for s in a["skills"]["preferred"]}
    sparse = analyze_jd("We are hiring a Data Analyst. Skills: Excel, SQL, Power BI. Good communication required.")
    assert sparse["role"] == "Data Analyst" and sparse["company"] is None
    assert sparse["academic"]["min_cgpa"] is None and sparse["academic"]["branches"] is None  # never invented
    assert "Minimum CGPA" in sparse["unspecified"] and "Accepted branches" in sparse["unspecified"]
    twice = analyze_jd("Eligibility: CGPA 7.0 for CSE and CGPA 8.0 for ECE. Python developer role.")
    assert twice["academic"]["min_cgpa"] is None and twice["notes"]  # ambiguous -> unspecified


def test_analyze_endpoint_text_docx_and_errors(world) -> None:  # type: ignore[no-untyped-def]
    tpo, _, _ = world
    assert tpo.post("/tpo/jd/analyze", data={"text": JD}).json()["academic"]["min_cgpa"] == 7.0
    from docx import Document

    d = Document()
    for line in JD.splitlines():
        d.add_paragraph(line)
    buf = io.BytesIO()
    d.save(buf)
    r = tpo.post("/tpo/jd/analyze", files={"file": ("jd.docx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
    assert r.status_code == 200 and r.json()["academic"]["branches"] == ["CSE"] and r.json()["filename"] == "jd.docx"
    assert tpo.post("/tpo/jd/analyze", files={"file": ("old.doc", b"\xd0\xcf\x11\xe0junk", "application/msword")}).status_code == 422
    assert tpo.post("/tpo/jd/analyze", data={"text": "too short"}).status_code == 422
    student = world[1]["asha"][0]
    assert student.post("/tpo/jd/analyze", data={"text": JD}).status_code == 403


# ----------------------------------------------------------------------------- the workflow

def test_full_workflow(world, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    tpo, people, drive = world
    uid = {k: u["id"] for k, (_, u) in people.items()}
    before = _snapshot(people)

    # Stage 1: academic filter over the bulk-imported records, existing reasons kept.
    run = tpo.post(f"/tpo/drives/{drive['id']}/outreach", json={"requirements": analyze_jd(JD)}).json()
    oid = run["id"]
    st = run["stats"]
    assert (st["total"], st["eligible"], st["ineligible"], st["needs_verification"]) == (8, 5, 2, 1)
    assert tpo.post(f"/tpo/drives/{drive['id']}/outreach", json={}).status_code == 409  # one active run per drive
    rows = {r["student_id"]: r for r in tpo.get(f"/tpo/outreach/{oid}/students").json()}
    assert rows[uid["ben"]]["academic_status"] == "ineligible" and any("CGPA" in x for x in rows[uid["ben"]]["academic_reasons"])
    assert any("Branch" in x for x in rows[uid["chitra"]]["academic_reasons"])
    assert rows[uid["dev"]]["academic_status"] == "needs_verification" and rows[uid["dev"]]["academic_reasons"] == ["CGPA not on record"]
    for k in ("ben", "chitra", "dev"):
        assert rows[uid[k]]["resume_status"] == "skipped"  # resumes of non-eligible students are never read

    # Stage 2: only eligible students' resumes, each failure isolated.
    run = tpo.post(f"/tpo/outreach/{oid}/process").json()
    assert run["status"] == "matched" and run["stats"]["resumes_done"] == 5
    rows = {r["student_id"]: r for r in tpo.get(f"/tpo/outreach/{oid}/students").json()}
    a = rows[uid["asha"]]
    assert a["resume_status"] == "processed" and a["suitability"] is not None and a["band"] in ("high", "medium", "low")
    assert a["required_match_pct"] is not None and "Python" in a["matched_required"] and a["projects"]
    assert rows[uid["esha"]]["resume_status"] == "missing"
    assert rows[uid["farid"]]["resume_status"] == "failed"
    assert rows[uid["gita"]]["resume_status"] == "password_protected"
    assert rows[uid["hari"]]["resume_status"] == "unsupported"
    assert {r["student_id"] for r in tpo.get(f"/tpo/outreach/{oid}/students", params={"view": "failed"}).json()} == {uid["farid"], uid["gita"], uid["hari"]}
    assert [r["student_id"] for r in tpo.get(f"/tpo/outreach/{oid}/students", params={"view": "missing"}).json()] == [uid["esha"]]

    # Student data untouched by the whole process.
    assert _snapshot(people) == before

    # Recipient list: only eligible + processed students can be on it.
    tpo.patch(f"/tpo/outreach/{oid}/settings", json={"include_bands": ["high", "medium", "low"]})
    final = tpo.get(f"/tpo/outreach/{oid}/students", params={"view": "final"}).json()
    assert [r["student_id"] for r in final] == [uid["asha"]]
    assert tpo.patch(f"/tpo/outreach/{oid}/students/{uid['esha']}", json={"included": True}).status_code == 409
    assert tpo.patch(f"/tpo/outreach/{oid}/settings", json={"email_body": "Hi {student_name}, {salary}"}).status_code == 422

    # No email before approval; no simulated email without a provider.
    assert tpo.post(f"/tpo/outreach/{oid}/dispatch").status_code == 409
    prev = tpo.get(f"/tpo/outreach/{oid}/preview").json()
    assert prev["recipients"] == 1 and "Junior ML Engineer" in prev["samples"][0]["subject"]
    assert "does not mean you have been selected" in prev["samples"][0]["body"]
    assert tpo.post(f"/tpo/outreach/{oid}/approve").json()["status"] == "approved"
    assert tpo.patch(f"/tpo/outreach/{oid}/students/{uid['asha']}", json={"included": False}).status_code == 409  # locked
    monkeypatch.setattr(get_settings(), "smtp_host", None)
    outbox().clear()
    r = tpo.post(f"/tpo/outreach/{oid}/dispatch")
    assert r.status_code == 409 and "No email provider" in r.json()["detail"] and outbox() == []

    # Dispatch with a provider: first attempt fails, a retry succeeds, never twice.
    monkeypatch.setattr(get_settings(), "smtp_host", "smtp.test")
    sent: list[tuple[str, str]] = []
    results = iter([(False, "Connection refused"), (True, "")])

    def fake_deliver(to: str, subject: str, body: str) -> tuple[bool, str]:
        ok, err = next(results)
        if ok:
            sent.append((to, subject))
        return ok, err

    monkeypatch.setattr(svc, "deliver", fake_deliver)
    run = tpo.post(f"/tpo/outreach/{oid}/dispatch").json()
    assert run["status"] == "dispatched" and run["stats"]["emails_failed"] == 1
    row = tpo.get(f"/tpo/outreach/{oid}/students", params={"view": "final"}).json()[0]
    assert row["email_status"] == "failed" and row["email_error"] == "Connection refused"
    run = tpo.post(f"/tpo/outreach/{oid}/dispatch").json()
    assert run["stats"]["emails_sent"] == 1 and len(sent) == 1 and sent[0][0] == people["asha"][1]["email"]
    assert tpo.post(f"/tpo/outreach/{oid}/dispatch").status_code == 409 and len(sent) == 1  # no duplicates
    asha = people["asha"][0]
    with SessionLocal() as db:
        assert db.scalars(select(Notification).where(Notification.user_id == uid["asha"], Notification.kind == "invitation")).first()

    # Reminders: only after 24 h without an answer, capped.
    assert tpo.post(f"/tpo/outreach/{oid}/remind").json() == {"sent": 0, "skipped": 1}
    with SessionLocal() as db:
        oc = db.scalars(select(OutreachCandidate).where(OutreachCandidate.outreach_id == oid, OutreachCandidate.student_id == uid["asha"])).one()
        oc.email_sent_at = datetime.now(timezone.utc) - timedelta(hours=25)
        db.commit()
    monkeypatch.setattr(svc, "deliver", lambda to, s, b: (sent.append((to, s)) or True, ""))
    assert tpo.post(f"/tpo/outreach/{oid}/remind").json()["sent"] == 1 and sent[-1][1].startswith("Reminder:")

    # Student response through the portal: apply goes through the existing apply flow.
    inv = asha.get("/student/invitations").json()
    assert inv[0]["drive_id"] == drive["id"] and inv[0]["response"] == "none"
    assert people["esha"][0].post(f"/student/invitations/{drive['id']}/respond", json={"action": "apply"}).status_code == 404
    r = asha.post(f"/student/invitations/{drive['id']}/respond", json={"action": "apply"})
    assert r.status_code == 200 and r.json()["response"] == "applied"
    with SessionLocal() as db:
        app_row = db.scalars(select(DriveApplication).where(DriveApplication.drive_id == drive["id"], DriveApplication.student_id == uid["asha"])).one()
        assert app_row.stage == "Applied" and app_row.source == "student"
    assert asha.post(f"/student/invitations/{drive['id']}/respond", json={"action": "decline"}).status_code == 409
    summary = tpo.get(f"/tpo/outreach/{oid}").json()
    assert summary["responses"]["applied"] == 1
    assert tpo.post(f"/tpo/outreach/{oid}/remind").json()["sent"] == 0  # answered: no more reminders

    # Every step is in the existing audit log.
    with SessionLocal() as db:
        actions = set(db.scalars(select(AuditLog.action).where(AuditLog.entity_id == drive["id"], AuditLog.action.like("outreach.%"))))
    assert {"outreach.filter", "outreach.process", "outreach.approve", "outreach.dispatch", "outreach.dispatched",
            "outreach.remind", "outreach.response", "outreach.settings"} <= actions

    # A second run for the same drive never re-invites Asha.
    run2 = tpo.post(f"/tpo/drives/{drive['id']}/outreach", json={}).json()
    tpo.post(f"/tpo/outreach/{run2['id']}/process")
    tpo.patch(f"/tpo/outreach/{run2['id']}/settings", json={"include_bands": ["high", "medium", "low"]})
    assert tpo.get(f"/tpo/outreach/{run2['id']}/students", params={"view": "final"}).json() == []
    assert tpo.patch(f"/tpo/outreach/{run2['id']}/students/{uid['asha']}", json={"included": True}).status_code == 409
    assert tpo.post(f"/tpo/outreach/{run2['id']}/cancel").json()["status"] == "cancelled"


def test_decline_and_resume_view(world, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    tpo, people, drive = world
    other_tpo, _ = make_client("tpo", institution_name="Other College")
    # A fresh drive so this test has its own run.
    d2 = tpo.post("/tpo/drives", json={"company": "Kestrel", "role": "Data Analyst", "jd_text": JD, "status": "open",
                                       "deadline": SOON, "rules": {"allowed_branches": ["CSE"], "min_cgpa": 7.0}}).json()
    oid = tpo.post(f"/tpo/drives/{d2['id']}/outreach", json={}).json()["id"]
    assert other_tpo.get(f"/tpo/outreach/{oid}").status_code == 404  # other colleges can't see it
    tpo.post(f"/tpo/outreach/{oid}/process")
    tpo.patch(f"/tpo/outreach/{oid}/settings", json={"include_bands": ["high", "medium", "low"]})
    asha_id = people["asha"][1]["id"]
    pdf = tpo.get(f"/tpo/outreach/{oid}/students/{asha_id}/resume")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert tpo.get(f"/tpo/outreach/{oid}/students/{people['esha'][1]['id']}/resume").status_code == 404
    tpo.post(f"/tpo/outreach/{oid}/approve")
    monkeypatch.setattr(get_settings(), "smtp_host", "smtp.test")
    monkeypatch.setattr(svc, "deliver", lambda to, s, b: (True, ""))
    tpo.post(f"/tpo/outreach/{oid}/dispatch")
    asha = people["asha"][0]
    assert asha.post(f"/student/invitations/{d2['id']}/respond", json={"action": "decline"}).json()["response"] == "declined"
    assert tpo.get(f"/tpo/outreach/{oid}").json()["responses"]["declined"] == 1


def test_matching_model_unavailable_fails_cleanly_and_can_retry(world, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    tpo, _, _ = world
    d3 = tpo.post("/tpo/drives", json={"company": "Orca", "role": "ML Intern", "jd_text": JD, "status": "open",
                                       "deadline": SOON, "rules": {"allowed_branches": ["CSE"]}}).json()
    oid = tpo.post(f"/tpo/drives/{d3['id']}/outreach", json={}).json()["id"]

    def boom(drive):  # type: ignore[no-untyped-def]
        raise RuntimeError("model download failed")

    monkeypatch.setattr(svc, "drive_features", boom)
    run = tpo.post(f"/tpo/outreach/{oid}/process").json()
    assert run["status"] == "failed" and "Matching model unavailable" in run["message"]
    monkeypatch.undo()
    assert tpo.post(f"/tpo/outreach/{oid}/process").json()["status"] == "matched"
