"""Placement outreach API: JD analysis, academic filter, resume matching, approval, invitation emails, responses.

TPO routes are scoped to the TPO's institution. Nothing here edits student records, resumes or the skills
extracted from resumes: the only writable things are the run's settings, the recipient list (before approval)
and the email template.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.tpo_drives import _drive
from app.auth.deps import require_roles, tpo_user
from app.campus import outreach as svc
from app.campus.jd_analysis import analyze_jd
from app.core.db import get_db
from app.models.campus import Drive
from app.models.outreach import DriveOutreach, OutreachCandidate
from app.models.user import StudentProfile, User
from app.parsing.documents import DocumentError, document_text
from app.services import resume_store

router = APIRouter(prefix="/tpo", tags=["tpo-outreach"])
student_router = APIRouter(prefix="/student", tags=["student-outreach"])
Student = Depends(require_roles("student"))

MAX_JD_BYTES = 5 * 1024 * 1024


class StartIn(BaseModel):
    requirements: dict[str, Any] | None = Field(default=None, description="JD analysis snapshot shown to the TPO")


class SettingsIn(BaseModel):
    high_cutoff: float | None = Field(default=None, ge=0, le=1)
    medium_cutoff: float | None = Field(default=None, ge=0, le=1)
    include_bands: list[Literal["high", "medium", "low"]] | None = None
    email_subject: str | None = Field(default=None, min_length=3, max_length=300)
    email_body: str | None = Field(default=None, min_length=20, max_length=10_000)
    auto_remind: bool | None = None


class IncludeIn(BaseModel):
    included: bool


class RespondIn(BaseModel):
    action: Literal["apply", "decline"]


def _run(db: Session, user: User, outreach_id: str) -> DriveOutreach:
    o = db.get(DriveOutreach, outreach_id)
    if o is None or o.institution_id != user.institution_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Outreach run not found")
    return o


def _summary(db: Session, o: DriveOutreach) -> dict[str, Any]:
    drive = db.get(Drive, o.drive_id)
    stats = o.stats or {}
    eligible = stats.get("eligible", 0)
    steps = [
        {"key": "jd", "label": "JD analysis", "state": "done" if o.requirements else "skipped"},
        {"key": "filter", "label": "Academic filtering", "state": "done", "detail": f"{eligible} of {stats.get('total', 0)} eligible"},
        {"key": "resumes", "label": "Resume processing",
         "state": "done" if o.processed_at else "running" if o.status == "processing" else "failed" if o.status == "failed" else "todo",
         "detail": f"{stats.get('resumes_done', 0)}/{stats.get('resumes_total', eligible)}"},
        {"key": "match", "label": "Candidate matching", "state": "done" if o.processed_at else "todo"},
        {"key": "list", "label": "Final candidate list", "state": "done" if o.processed_at else "todo",
         "detail": f"{stats.get('included', 0)} recipients" if o.processed_at else None},
        {"key": "approve", "label": "TPO approval",
         "state": "done" if o.approved_at else "cancelled" if o.status == "cancelled" else "pending" if o.status == "matched" else "todo"},
        {"key": "dispatch", "label": "Email dispatch",
         "state": "done" if o.status == "dispatched" else "running" if o.status == "dispatching" else "todo",
         "detail": f"{stats.get('emails_sent', 0)} sent, {stats.get('emails_failed', 0)} failed" if o.dispatched_at else None},
        {"key": "responses", "label": "Student responses", "state": "running" if o.status == "dispatched" else "todo"},
    ]
    responses = {"applied": 0, "declined": 0, "none": 0}
    if o.status == "dispatched":
        for oc in db.scalars(select(OutreachCandidate).where(OutreachCandidate.outreach_id == o.id, OutreachCandidate.email_status == "sent")):
            responses[svc.responded(db, oc, o.drive_id)] += 1
    return {
        "id": o.id, "drive_id": o.drive_id, "company": drive.company if drive else "", "role": drive.role if drive else "",
        "drive_status": drive.status if drive else None, "status": o.status, "message": o.message, "stats": stats,
        "requirements": o.requirements, "high_cutoff": o.high_cutoff, "medium_cutoff": o.medium_cutoff,
        "include_bands": o.include_bands, "auto_remind": o.auto_remind, "steps": steps, "responses": responses,
        "provider_configured": svc.email_provider_configured(),
        "created_at": o.created_at, "processed_at": o.processed_at, "approved_at": o.approved_at, "dispatched_at": o.dispatched_at,
    }


# ----------------------------------------------------------------------------- JD analysis

@router.post("/jd/analyze")
async def analyze(
    file: UploadFile | None = File(None, description="JD as PDF, DOCX or .txt"),
    text: str | None = Form(None),
    user: User = Depends(tpo_user),
) -> dict[str, Any]:
    filename = None
    if file is not None:
        data = await file.read(MAX_JD_BYTES + 1)
        if len(data) > MAX_JD_BYTES:
            raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "JD file larger than 5 MB")
        try:
            text = document_text(data, file.filename).text
        except DocumentError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
        filename = file.filename
    if not text or len(text.strip()) < 30:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Provide a JD file or at least 30 characters of text")
    return {**analyze_jd(text), "filename": filename}


# ----------------------------------------------------------------------------- runs

@router.post("/drives/{drive_id}/outreach", status_code=status.HTTP_201_CREATED)
def start_run(drive_id: str, body: StartIn, user: User = Depends(tpo_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    drive = _drive(db, user, drive_id)
    o = svc.start(db, drive, user, body.requirements)
    db.commit()
    return _summary(db, o)


@router.get("/drives/{drive_id}/outreach")
def latest_run(drive_id: str, user: User = Depends(tpo_user), db: Session = Depends(get_db)) -> dict[str, Any] | None:
    drive = _drive(db, user, drive_id)
    o = db.scalars(select(DriveOutreach).where(DriveOutreach.drive_id == drive.id).order_by(DriveOutreach.created_at.desc())).first()
    return _summary(db, o) if o else None


@router.get("/outreach/{outreach_id}")
def get_run(outreach_id: str, user: User = Depends(tpo_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    return _summary(db, _run(db, user, outreach_id))


VIEWS = {
    "all": lambda r: True,
    "eligible": lambda r: r.academic_status == "eligible",
    "ineligible": lambda r: r.academic_status == "ineligible",
    "needs_verification": lambda r: r.academic_status == "needs_verification",
    "final": lambda r: r.included,
    "high": lambda r: r.band == "high",
    "medium": lambda r: r.band == "medium",
    "other": lambda r: r.academic_status == "eligible" and r.resume_status == "processed" and r.band == "low",
    "missing": lambda r: r.academic_status == "eligible" and r.resume_status == "missing",
    "failed": lambda r: r.academic_status == "eligible" and r.resume_status in svc.FAILED_RESUME,
    "invited": lambda r: r.email_status in ("sent", "failed"),
}


@router.get("/outreach/{outreach_id}/students")
def students(
    outreach_id: str,
    view: str = Query("all"),
    user: User = Depends(tpo_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    o = _run(db, user, outreach_id)
    if view not in VIEWS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"view must be one of {sorted(VIEWS)}")
    rows = [r for r in db.scalars(select(OutreachCandidate).where(OutreachCandidate.outreach_id == o.id)) if VIEWS[view](r)]
    rows.sort(key=lambda r: ({"eligible": 0, "needs_verification": 1, "ineligible": 2}.get(r.academic_status, 3),
                             -(r.suitability if r.suitability is not None else -1)))
    out = []
    for rank, r in enumerate(rows, start=1):
        u = db.get(User, r.student_id)
        s = r.scores or {}
        d = r.derived or {}
        out.append({
            "rank": rank, "student_id": r.student_id, "name": u.full_name if u else "", "email": u.email if u else "",
            **svc.profile_snapshot(db, r.student_id),
            "academic_status": r.academic_status, "academic_reasons": r.academic_reasons,
            "resume_status": r.resume_status, "resume_error": r.resume_error, "resume_version": r.resume_version,
            "suitability": s.get("suitability"), "band": r.band,
            "required_match_pct": s.get("required_match_pct"), "preferred_match_pct": s.get("preferred_match_pct"),
            "project_relevance": s.get("project_relevance"), "experience_relevance": s.get("experience_relevance"),
            "matched_required": s.get("matched_required", []), "missing_required": s.get("missing_required", []),
            "projects": [p.get("name") for p in d.get("projects", [])][:3],
            "internships": sum(1 for e in d.get("experience", []) if e.get("internship")),
            "included": r.included, "email_status": r.email_status, "email_error": r.email_error,
            "email_sent_at": r.email_sent_at, "reminders_sent": r.reminders_sent,
            "response": svc.responded(db, r, o.drive_id), "responded_at": r.responded_at,
        })
    return out


@router.get("/outreach/{outreach_id}/students/{student_id}/resume")
def student_resume(outreach_id: str, student_id: str, user: User = Depends(tpo_user), db: Session = Depends(get_db)) -> Response:
    """The student's original resume, read-only, for students in this run who consented to sharing."""
    o = _run(db, user, outreach_id)
    oc = db.scalars(select(OutreachCandidate).where(OutreachCandidate.outreach_id == o.id, OutreachCandidate.student_id == student_id)).first()
    prof = db.scalars(select(StudentProfile).where(StudentProfile.user_id == student_id)).first()
    if oc is None or prof is None or prof.institution_id != user.institution_id or not prof.has_consent:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Resume not available")
    data = resume_store.load(oc.resume_candidate_id) if oc.resume_candidate_id else None
    if not data:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Resume file not on record")
    media = "application/pdf" if data.startswith(b"%PDF") else "application/octet-stream"
    return Response(content=data, media_type=media, headers={"Content-Disposition": f'inline; filename="{prof.roll_no or "resume"}.pdf"'})


@router.post("/outreach/{outreach_id}/process", status_code=status.HTTP_202_ACCEPTED)
def process(outreach_id: str, user: User = Depends(tpo_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    o = _run(db, user, outreach_id)
    svc.start_processing(db, o, user)
    db.refresh(o)
    return _summary(db, o)


@router.patch("/outreach/{outreach_id}/settings")
def settings(outreach_id: str, body: SettingsIn, user: User = Depends(tpo_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    o = _run(db, user, outreach_id)
    svc.update_settings(db, o, user, body.model_dump(exclude_none=True))
    db.commit()
    return _summary(db, o)


@router.patch("/outreach/{outreach_id}/students/{student_id}")
def include(outreach_id: str, student_id: str, body: IncludeIn, user: User = Depends(tpo_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    o = _run(db, user, outreach_id)
    svc.set_included(db, o, user, student_id, body.included)
    db.commit()
    return _summary(db, o)


@router.get("/outreach/{outreach_id}/preview")
def preview(outreach_id: str, user: User = Depends(tpo_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    return svc.preview(db, _run(db, user, outreach_id))


@router.post("/outreach/{outreach_id}/approve")
def approve(outreach_id: str, user: User = Depends(tpo_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    o = _run(db, user, outreach_id)
    svc.approve(db, o, user)
    db.commit()
    return _summary(db, o)


@router.post("/outreach/{outreach_id}/cancel")
def cancel(outreach_id: str, user: User = Depends(tpo_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    o = _run(db, user, outreach_id)
    svc.cancel(db, o, user)
    db.commit()
    return _summary(db, o)


@router.post("/outreach/{outreach_id}/dispatch", status_code=status.HTTP_202_ACCEPTED)
def dispatch(outreach_id: str, user: User = Depends(tpo_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    o = _run(db, user, outreach_id)
    svc.start_dispatch(db, o, user)
    db.refresh(o)
    return _summary(db, o)


@router.post("/outreach/{outreach_id}/remind")
def remind(outreach_id: str, user: User = Depends(tpo_user), db: Session = Depends(get_db)) -> dict[str, int]:
    o = _run(db, user, outreach_id)
    out = svc.send_reminders(db, o, user)
    db.commit()
    return out


# ----------------------------------------------------------------------------- student side

@student_router.get("/invitations")
def my_invitations(user: User = Student, db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    rows = db.execute(
        select(DriveOutreach, OutreachCandidate, Drive)
        .join(OutreachCandidate, OutreachCandidate.outreach_id == DriveOutreach.id)
        .join(Drive, Drive.id == DriveOutreach.drive_id)
        .where(OutreachCandidate.student_id == user.id, OutreachCandidate.email_status == "sent")
        .order_by(OutreachCandidate.email_sent_at.desc())
    ).all()
    seen: set[str] = set()
    out = []
    for o, oc, d in rows:
        if d.id in seen:
            continue
        seen.add(d.id)
        out.append({"drive_id": d.id, "company": d.company, "role": d.role, "deadline": d.deadline,
                    "invited_at": oc.email_sent_at, "response": svc.responded(db, oc, d.id), "responded_at": oc.responded_at})
    return out


@student_router.post("/invitations/{drive_id}/respond")
def respond(drive_id: str, body: RespondIn, user: User = Student, db: Session = Depends(get_db)) -> dict[str, Any]:
    drive = db.get(Drive, drive_id)
    if drive is None or drive.institution_id != user.institution_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Drive not found")
    oc = svc.respond(db, user, drive, body.action)
    db.commit()
    return {"drive_id": drive_id, "response": oc.response, "responded_at": oc.responded_at}
