"""Placement outreach orchestrator.

    JD analysis -> Stage 1 academic filter -> Stage 2 resume processing (eligible students only)
    -> JD-based matching -> final candidate list -> TPO approval -> invitation emails -> student response

Reuses the existing pieces: the eligibility engine (evaluate_drive), the open-market scorer (rank evidence),
the resume pipeline, the email sender, in-app notifications, the apply flow and the audit log.
Student academic records, profiles and resumes are read-only here.

Emails are never sent without an approved recipient list, never sent twice to the same student for a drive,
and never "simulated": with no SMTP server configured, dispatch is refused.
"""

from __future__ import annotations

import string
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.campus.drives import drive_features, evaluate_drive
from app.campus.lifecycle import apply as apply_to_drive
from app.campus.resume_intel import derive, read_resume, relevance
from app.core.config import get_settings
from app.core.db import SessionLocal
from app.core.logging import get_logger
from app.embeddings.encoder import get_encoder
from app.embeddings.faiss_index import get_index
from app.matching.service import build_profile, get_scorer
from app.models.campus import Drive, DriveApplication
from app.models.candidate import Candidate
from app.models.outreach import DriveOutreach, OutreachCandidate
from app.models.user import StudentProfile, User
from app.services.audit import audit
from app.services.notify import notify, send_email

log = get_logger(__name__)

RUN_INLINE = False  # tests: run background work in the calling thread
ACTIVE = {"filtered", "processing", "matched", "approved", "dispatching"}
FAILED_RESUME = {"failed", "password_protected", "unsupported"}
MAX_ATTEMPTS = 3

DEFAULT_SUBJECT = "Placement opportunity: {role} at {company}"
DEFAULT_BODY = """Dear {student_name},

We are pleased to inform you that you have been identified as an eligible candidate for the upcoming campus recruitment drive conducted by {company} for the position of {role}.

Based on the company's eligibility requirements and resume-based screening, you are invited to apply for this opportunity.

Please review the job description and recruitment details on the placement portal:
{drive_link}

Kindly confirm your interest (Apply) or let us know you are not interested before the deadline: {deadline}.

Further details regarding the recruitment process will be communicated through the placement portal ({portal_link}).

Please note: this is an invitation to apply. It does not mean you have been selected or hired by the company.

Best regards,
Placement & Training Department"""
PLACEHOLDERS = {"student_name", "company", "role", "deadline", "drive_link", "jd_link", "portal_link"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(d: datetime | None) -> datetime | None:
    return d.replace(tzinfo=timezone.utc) if d is not None and d.tzinfo is None else d


def email_provider_configured() -> bool:
    return bool(get_settings().smtp_host)


def validate_template(subject: str, body: str) -> None:
    for text in (subject, body):
        try:
            names = {f for _, f, _, _ in string.Formatter().parse(text) if f}
        except ValueError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Template error: {exc}") from exc
        unknown = names - PLACEHOLDERS
        if unknown:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                f"Unknown placeholder(s) {sorted(unknown)}; use {sorted(PLACEHOLDERS)}")


# ----------------------------------------------------------------------------- Stage 1: academic filtering

def classify(reasons: list[str], eligible: bool) -> str:
    if eligible:
        return "eligible"
    # Only missing data, no definite failure: a person has to check the record.
    if reasons and all("not on record" in r for r in reasons):
        return "needs_verification"
    return "ineligible"


def start(db: Session, drive: Drive, actor: User, requirements: dict[str, Any] | None = None) -> DriveOutreach:
    running = db.scalars(select(DriveOutreach).where(DriveOutreach.drive_id == drive.id, DriveOutreach.status.in_(ACTIVE))).first()
    if running is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "An outreach run for this drive is already in progress; finish or cancel it first")
    o = DriveOutreach(
        drive_id=drive.id, institution_id=drive.institution_id, status="filtered", created_by=actor.id,
        requirements=requirements or {}, email_subject=DEFAULT_SUBJECT, email_body=DEFAULT_BODY,
    )
    db.add(o)
    db.flush()
    counts = {"eligible": 0, "ineligible": 0, "needs_verification": 0}
    for rec in evaluate_drive(db, drive):  # existing engine, existing reasons; read-only
        st = classify(rec.verdict.reasons, rec.verdict.eligible)
        counts[st] += 1
        db.add(OutreachCandidate(
            outreach_id=o.id, student_id=rec.user.id, academic_status=st, academic_reasons=list(rec.verdict.reasons),
            resume_status="pending" if st == "eligible" else "skipped",
        ))
    o.stats = {"total": sum(counts.values()), **counts, "resumes_total": counts["eligible"], "resumes_done": 0}
    audit(db, actor, "outreach.filter", "drive", drive.id, after={"outreach_id": o.id, **o.stats})
    return o


# ----------------------------------------------------------------------------- Stage 2: resumes + matching

def start_processing(db: Session, o: DriveOutreach, actor: User) -> None:
    if o.status not in ("filtered", "failed", "matched"):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Resume processing can't start while the run is '{o.status}'")
    if o.status == "matched":  # re-run: only students whose resumes failed or were missing get another try
        for oc in _rows(db, o):
            if oc.academic_status == "eligible" and oc.resume_status != "processed":
                oc.resume_status = "pending"
    o.status, o.message = "processing", ""
    audit(db, actor, "outreach.process", "drive", o.drive_id, after={"outreach_id": o.id})
    db.commit()
    if RUN_INLINE:
        process(o.id)
        return
    threading.Thread(target=process, args=(o.id,), daemon=True, name=f"outreach-{o.id[:8]}").start()


def _latest_resume(db: Session, student_id: str) -> Candidate | None:
    return db.scalars(select(Candidate).where(Candidate.user_id == student_id).order_by(Candidate.created_at.desc())).first()


def process(outreach_id: str) -> None:
    """Background worker: one student's failure never stops the batch."""
    with SessionLocal() as db:
        o = db.get(DriveOutreach, outreach_id)
        if o is None:
            return
        drive = db.get(Drive, o.drive_id)
        try:
            feats = drive_features(drive)  # type: ignore[arg-type]
            scorer, enc = get_scorer(), get_encoder()
            index = get_index()
            idf = index.idf if index else {}
        except Exception as exc:  # noqa: BLE001 - model or index unavailable
            log.exception("outreach %s: matching model unavailable", outreach_id)
            o.status, o.message = "failed", f"Matching model unavailable: {exc}. Try again later."
            db.commit()
            return
        todo = [oc for oc in _rows(db, o) if oc.academic_status == "eligible" and oc.resume_status == "pending"]
        done = sum(1 for oc in _rows(db, o) if oc.academic_status == "eligible" and oc.resume_status != "pending")
        for oc in todo:
            try:
                cand = _latest_resume(db, oc.student_id)
                rr = read_resume(cand)
                oc.resume_candidate_id = cand.id if cand else None
                oc.resume_version = rr.version
                if rr.status != "processed" or rr.result is None:
                    oc.resume_status, oc.resume_error = rr.status, rr.error[:300]
                    oc.derived, oc.scores, oc.suitability, oc.band = {}, {}, None, None
                else:
                    d = derive(rr.result)
                    bd = scorer.score(build_profile(cand), feats, idf)  # existing ranking model  # type: ignore[arg-type]
                    targets = [feats.resp_vec, feats.doc_vec]
                    proj = relevance(enc, scorer.cal, [f"{p['name']}. {p['description']}" for p in d["projects"]], targets)
                    exp = relevance(enc, scorer.cal, [f"{e['title']}. {e['description']}" for e in d["experience"]], targets)
                    req = feats.required
                    pref = feats.preferred
                    req_pct = round(100 * (len(req) - len(bd.missing_required)) / len(req)) if req else None
                    pref_pct = round(100 * (len(pref) - len(bd.missing_preferred)) / len(pref)) if pref else None
                    evidence = max(proj or 0.0, exp or 0.0)
                    suit = max(0.0, min(1.0, 0.7 * bd.score + 0.3 * evidence))
                    oc.derived = d
                    oc.scores = {
                        "suitability": round(suit, 4), "profile_match": round(bd.score, 4),
                        "required_match_pct": req_pct, "preferred_match_pct": pref_pct,
                        "project_relevance": None if proj is None else round(proj, 3),
                        "experience_relevance": None if exp is None else round(exp, 3),
                        "matched_required": [m.name for m in bd.matched if m.type == "required"][:8],
                        "missing_required": [m.name for m in bd.missing_required][:8],
                        "matched_preferred": [m.name for m in bd.matched if m.type != "required"][:6],
                    }
                    oc.suitability = round(suit, 4)
                    oc.resume_status, oc.resume_error = "processed", ""
            except Exception as exc:  # noqa: BLE001 - isolate per student
                log.exception("outreach %s: student %s failed", outreach_id, oc.student_id)
                oc.resume_status, oc.resume_error = "failed", f"Processing error: {exc}"[:300]
            done += 1
            o.stats = {**(o.stats or {}), "resumes_done": done}
            db.commit()
        finalize(db, o)
        o.status, o.processed_at = "matched", _now()
        db.commit()


def _rows(db: Session, o: DriveOutreach) -> list[OutreachCandidate]:
    return list(db.scalars(select(OutreachCandidate).where(OutreachCandidate.outreach_id == o.id)))


def _already_invited(db: Session, o: DriveOutreach) -> set[str]:
    """Students already emailed about this drive in an earlier run (never invite twice)."""
    earlier = select(DriveOutreach.id).where(DriveOutreach.drive_id == o.drive_id, DriveOutreach.id != o.id)
    return set(db.scalars(select(OutreachCandidate.student_id).where(
        OutreachCandidate.outreach_id.in_(earlier), OutreachCandidate.email_status == "sent")))


def band_of(score: float | None, o: DriveOutreach) -> str | None:
    if score is None:
        return None
    return "high" if score >= o.high_cutoff else "medium" if score >= o.medium_cutoff else "low"


def finalize(db: Session, o: DriveOutreach, keep_manual: bool = False) -> None:
    """Bands and the default recipient list: eligible, resume processed, band in the chosen bands."""
    invited = _already_invited(db, o)
    rows = _rows(db, o)
    for oc in rows:
        oc.band = band_of(oc.suitability, o) if oc.resume_status == "processed" else None
        default = (oc.academic_status == "eligible" and oc.resume_status == "processed"
                   and oc.band in (o.include_bands or []) and oc.student_id not in invited)
        if not keep_manual:
            oc.included = default
        elif oc.student_id in invited or oc.resume_status != "processed" or oc.academic_status != "eligible":
            oc.included = False
    elig = [r for r in rows if r.academic_status == "eligible"]
    o.stats = {
        **(o.stats or {}),
        "processed": sum(r.resume_status == "processed" for r in elig),
        "missing": sum(r.resume_status == "missing" for r in elig),
        "failed": sum(r.resume_status in FAILED_RESUME for r in elig),
        "high": sum(r.band == "high" for r in elig), "medium": sum(r.band == "medium" for r in elig),
        "low": sum(r.band == "low" for r in elig), "included": sum(r.included for r in rows),
        "already_invited": len(invited & {r.student_id for r in elig}),
    }


# ----------------------------------------------------------------------------- TPO review and approval

def _editable(o: DriveOutreach) -> None:
    if o.status != "matched":
        raise HTTPException(status.HTTP_409_CONFLICT, "The recipient list can only change after matching and before approval")


def update_settings(db: Session, o: DriveOutreach, actor: User, changes: dict[str, Any]) -> None:
    _editable(o)
    if "email_subject" in changes or "email_body" in changes:
        validate_template(changes.get("email_subject", o.email_subject), changes.get("email_body", o.email_body))
    hi, mid = changes.get("high_cutoff", o.high_cutoff), changes.get("medium_cutoff", o.medium_cutoff)
    if not (0 <= mid <= hi <= 1):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Cutoffs must satisfy 0 <= medium <= high <= 1")
    before = {k: getattr(o, k) for k in changes}
    for k, v in changes.items():
        setattr(o, k, v)
    if {"high_cutoff", "medium_cutoff", "include_bands"} & changes.keys():
        finalize(db, o)
    audit(db, actor, "outreach.settings", "drive", o.drive_id, before={"outreach_id": o.id, **_short(before)},
          after={"outreach_id": o.id, **_short(changes)})


def _short(d: dict[str, Any]) -> dict[str, Any]:
    return {k: (v[:80] + "..." if isinstance(v, str) and len(v) > 80 else v) for k, v in d.items()}


def set_included(db: Session, o: DriveOutreach, actor: User, student_id: str, included: bool) -> OutreachCandidate:
    _editable(o)
    oc = db.scalars(select(OutreachCandidate).where(OutreachCandidate.outreach_id == o.id, OutreachCandidate.student_id == student_id)).first()
    if oc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Student not in this run")
    if included and (oc.academic_status != "eligible" or oc.resume_status != "processed"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Only academically eligible students with a processed resume can be invited")
    if included and oc.student_id in _already_invited(db, o):
        raise HTTPException(status.HTTP_409_CONFLICT, "This student was already invited to this drive")
    oc.included = included
    o.stats = {**(o.stats or {}), "included": sum(r.included for r in _rows(db, o))}
    audit(db, actor, "outreach.recipient", "drive", o.drive_id,
          after={"outreach_id": o.id, "student_id": student_id, "included": included})
    return oc


def approve(db: Session, o: DriveOutreach, actor: User) -> None:
    _editable(o)
    n = sum(r.included for r in _rows(db, o))
    if n == 0:
        raise HTTPException(status.HTTP_409_CONFLICT, "The recipient list is empty")
    o.status, o.approved_by, o.approved_at = "approved", actor.id, _now()
    audit(db, actor, "outreach.approve", "drive", o.drive_id, after={"outreach_id": o.id, "recipients": n})


def cancel(db: Session, o: DriveOutreach, actor: User) -> None:
    if o.status in ("dispatching", "dispatched", "cancelled"):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Can't cancel a run that is '{o.status}'")
    before = o.status
    o.status, o.cancelled_at = "cancelled", _now()
    audit(db, actor, "outreach.cancel", "drive", o.drive_id, before={"outreach_id": o.id, "status": before},
          after={"outreach_id": o.id, "status": "cancelled"})


# ----------------------------------------------------------------------------- emails

def _context(drive: Drive, student: User) -> dict[str, str]:
    base = get_settings().app_public_url.rstrip("/")
    deadline = _aware(drive.deadline)
    return {
        "student_name": student.full_name or "Student", "company": drive.company, "role": drive.role,
        "deadline": deadline.astimezone(timezone(timedelta(hours=5, minutes=30))).strftime("%d %b %Y, %I:%M %p IST") if deadline else "see the portal",
        "drive_link": f"{base}/campus/{drive.id}", "jd_link": f"{base}/campus/{drive.id}", "portal_link": f"{base}/campus",
    }


def render(o: DriveOutreach, drive: Drive, student: User) -> tuple[str, str]:
    ctx = _context(drive, student)
    return o.email_subject.format(**ctx), o.email_body.format(**ctx)


def preview(db: Session, o: DriveOutreach, limit: int = 3) -> dict[str, Any]:
    drive = db.get(Drive, o.drive_id)
    recipients = [r for r in _rows(db, o) if r.included]
    samples = []
    for r in recipients[:limit]:
        u = db.get(User, r.student_id)
        subject, body = render(o, drive, u)  # type: ignore[arg-type]
        samples.append({"to": u.email, "name": u.full_name, "subject": subject, "body": body})  # type: ignore[union-attr]
    return {"recipients": len(recipients), "samples": samples, "provider_configured": email_provider_configured(),
            "subject_template": o.email_subject, "body_template": o.email_body, "placeholders": sorted(PLACEHOLDERS)}


def _check_sendable(drive: Drive) -> None:
    if not email_provider_configured():
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "No email provider is configured. Set SMTP_HOST, SMTP_USER, SMTP_PASSWORD and SMTP_FROM in .env, then try again.")
    if drive.status != "open":
        raise HTTPException(status.HTTP_409_CONFLICT, "Open the drive for applications before inviting students")
    deadline = _aware(drive.deadline)
    if deadline is not None and _now() > deadline:
        raise HTTPException(status.HTTP_409_CONFLICT, "The drive's application deadline has passed")


def start_dispatch(db: Session, o: DriveOutreach, actor: User) -> None:
    """Send to approved recipients. Safe to call again: only unsent or failed (under the retry cap) are tried."""
    if o.status not in ("approved", "dispatched"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Approve the recipient list before sending emails")
    drive = db.get(Drive, o.drive_id)
    _check_sendable(drive)  # type: ignore[arg-type]
    pending = [r for r in _rows(db, o) if r.included and r.email_status != "sent" and r.email_attempts < MAX_ATTEMPTS]
    if not pending:
        raise HTTPException(status.HTTP_409_CONFLICT, "Nothing to send: every approved student has been emailed (or reached the retry limit)")
    o.status = "dispatching"
    audit(db, actor, "outreach.dispatch", "drive", o.drive_id, after={"outreach_id": o.id, "to_send": len(pending)})
    db.commit()
    if RUN_INLINE:
        dispatch(o.id, actor.id)
        return
    threading.Thread(target=dispatch, args=(o.id, actor.id), daemon=True, name=f"outreach-mail-{o.id[:8]}").start()


def deliver(to: str, subject: str, body: str) -> tuple[bool, str]:
    """One email through the existing sender (SMTP only: callers check a provider is configured)."""
    ok = send_email(to, subject, body)
    return ok, "" if ok else "The mail server rejected or did not accept the message (see server log)"


def dispatch(outreach_id: str, actor_id: str | None) -> None:
    with SessionLocal() as db:
        o = db.get(DriveOutreach, outreach_id)
        drive = db.get(Drive, o.drive_id) if o else None
        if o is None or drive is None:
            return
        sent = failed = 0
        for oc in _rows(db, o):
            if not oc.included or oc.email_status == "sent" or oc.email_attempts >= MAX_ATTEMPTS:
                continue
            student = db.get(User, oc.student_id)
            if student is None:
                continue
            subject, body = render(o, drive, student)
            oc.email_attempts += 1
            try:
                ok, err = deliver(student.email, subject, body)
            except Exception as exc:  # noqa: BLE001
                ok, err = False, f"Send error: {exc}"
            if ok:
                oc.email_status, oc.email_sent_at, oc.email_error = "sent", _now(), ""
                notify(db, student, "invitation", f"Invitation: {drive.role} at {drive.company}",
                       "Your placement office invites you to apply. Open the drive to apply or decline.",
                       link=f"/campus/{drive.id}", dedupe_key=f"outreach:{drive.id}:invite", email=False)
                sent += 1
            else:
                oc.email_status, oc.email_error = "failed", err[:300]
                failed += 1
            db.commit()
        o.status, o.dispatched_at = "dispatched", o.dispatched_at or _now()
        rows = _rows(db, o)
        o.stats = {**(o.stats or {}), "emails_sent": sum(r.email_status == "sent" for r in rows),
                   "emails_failed": sum(r.email_status == "failed" for r in rows)}
        actor = db.get(User, actor_id) if actor_id else None
        audit(db, actor, "outreach.dispatched", "drive", o.drive_id, institution_id=o.institution_id,
              after={"outreach_id": o.id, "sent": sent, "failed": failed})
        db.commit()


def responded(db: Session, oc: OutreachCandidate, drive_id: str) -> str:
    """Stored response, or 'applied' when the student applied through the normal drive page."""
    if oc.response != "none":
        return oc.response
    app = db.scalars(select(DriveApplication).where(DriveApplication.drive_id == drive_id, DriveApplication.student_id == oc.student_id)).first()
    return "applied" if app is not None and app.stage != "Withdrawn" else "none"


def send_reminders(db: Session, o: DriveOutreach, actor: User | None) -> dict[str, int]:
    if o.status != "dispatched":
        raise HTTPException(status.HTTP_409_CONFLICT, "Reminders are for runs whose invitations have been sent")
    drive = db.get(Drive, o.drive_id)
    _check_sendable(drive)  # type: ignore[arg-type]
    cap, now, sent, skipped = get_settings().outreach_max_reminders, _now(), 0, 0
    for oc in _rows(db, o):
        if not oc.included or oc.email_status != "sent" or responded(db, oc, o.drive_id) != "none":
            continue
        last = _aware(oc.last_reminder_at or oc.email_sent_at)
        if oc.reminders_sent >= cap or (last is not None and now - last < timedelta(hours=24)):
            skipped += 1
            continue
        student = db.get(User, oc.student_id)
        subject, body = render(o, drive, student)  # type: ignore[arg-type]
        ok, _ = deliver(student.email, "Reminder: " + subject, body)  # type: ignore[union-attr]
        if ok:
            oc.reminders_sent += 1
            oc.last_reminder_at = now
            sent += 1
    audit(db, actor, "outreach.remind", "drive", o.drive_id, institution_id=o.institution_id,
          after={"outreach_id": o.id, "sent": sent, "skipped": skipped})
    return {"sent": sent, "skipped": skipped}


def due_reminders() -> None:
    """Scheduler job: automatic reminders for runs that allow them (same limits as the manual button)."""
    with SessionLocal() as db:
        for o in db.scalars(select(DriveOutreach).where(DriveOutreach.status == "dispatched", DriveOutreach.auto_remind.is_(True))):
            try:
                send_reminders(db, o, None)
                db.commit()
            except HTTPException:
                db.rollback()  # no provider, drive closed or deadline passed: nothing to do


# ----------------------------------------------------------------------------- student side

def my_invitation(db: Session, student: User, drive_id: str) -> tuple[DriveOutreach, OutreachCandidate] | None:
    row = db.execute(
        select(DriveOutreach, OutreachCandidate)
        .join(OutreachCandidate, OutreachCandidate.outreach_id == DriveOutreach.id)
        .where(DriveOutreach.drive_id == drive_id, OutreachCandidate.student_id == student.id, OutreachCandidate.email_status == "sent")
        .order_by(OutreachCandidate.email_sent_at.desc())
    ).first()
    return (row[0], row[1]) if row else None


def respond(db: Session, student: User, drive: Drive, action: str) -> OutreachCandidate:
    found = my_invitation(db, student, drive.id)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No invitation for this drive")
    o, oc = found
    current = responded(db, oc, drive.id)
    if action == "apply":
        if current != "applied":
            apply_to_drive(db, student, drive)  # existing flow: eligibility, deadline and resume checks
        oc.response = "applied"
    else:
        if current == "applied":
            raise HTTPException(status.HTTP_409_CONFLICT, "You already applied. To withdraw, use Withdraw on the drive page.")
        oc.response = "declined"
    oc.responded_at = _now()
    audit(db, student, "outreach.response", "drive", drive.id, institution_id=o.institution_id,
          after={"outreach_id": o.id, "response": oc.response})
    return oc


def profile_snapshot(db: Session, student_id: str) -> dict[str, Any]:
    """Read-only view of the academic record for the TPO review table."""
    p = db.scalars(select(StudentProfile).where(StudentProfile.user_id == student_id)).first()
    if p is None:
        return {}
    return {"roll_no": p.roll_no, "branch": p.branch, "batch_year": p.batch_year, "cgpa": p.cgpa,
            "active_backlogs": p.active_backlogs, "tenth_pct": p.tenth_pct, "twelfth_pct": p.twelfth_pct}
