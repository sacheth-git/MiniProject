"""Stage 2 of placement outreach: read a student's latest resume and derive matching evidence.

Reuses the existing resume pipeline (section detection, PII masking, skill extraction). Produces a derived
record for one drive: skills by category, projects, experience and certifications, tagged with the resume
version it came from. Read-only: never writes to the Candidate row, the student profile or the stored file.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any

import numpy as np

from app.campus.jd_analysis import skill_categories, skill_group
from app.models.candidate import Candidate
from app.parsing.documents import DocumentError, document_text
from app.services import resume_store
from app.services.resume_pipeline import ResumeResult, process_text

DOMAINS = {
    "ml_ai": "Machine learning and AI", "ml_libraries": "Machine learning and AI",
    "web_backend": "Web development", "web_frontend": "Web development", "mobile": "Mobile development",
    "data_engineering": "Data", "analytics_bi": "Data", "databases": "Data",
    "cloud": "Cloud and DevOps", "devops": "Cloud and DevOps",
    "embedded_electronics": "Embedded systems", "networking_systems": "Systems and networking",
    "security": "Security", "mechanical_civil": "Core engineering", "testing_qa": "Software testing",
}
BULLET = "-•*·▪●◦–►✓"


@dataclass
class ResumeRead:
    status: str  # processed | missing | failed | password_protected | unsupported
    error: str = ""
    version: str | None = None
    result: ResumeResult | None = None


def read_resume(cand: Candidate | None) -> ResumeRead:
    """Latest stored resume -> parsed result, or a clear status saying why not."""
    if cand is None:
        return ResumeRead("missing", "No resume uploaded")
    data = resume_store.load(cand.id)
    if data:
        version = "file-" + hashlib.sha256(data).hexdigest()[:16]
        try:
            doc = document_text(data, cand.filename, allow_plain_text=False)
        except DocumentError as exc:
            return ResumeRead(exc.kind, str(exc), version)
        text, pages = doc.text, doc.pages or 1
    elif cand.raw_text:
        # The original file is gone (deleted or never kept) but the text parsed at upload is on record.
        text, pages = cand.raw_text, cand.pages or 1
        version = "text-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    else:
        return ResumeRead("missing", "Resume file and text are not on record")
    if len(text.strip()) < 40:
        return ResumeRead("failed", "Resume has too little readable text", version)
    result = process_text(text, bias_aware=True, use_embeddings=False, pages=pages)
    return ResumeRead("processed", "", version, result)


def _entries(section: str) -> list[list[str]]:
    """Split a projects/experience section into entries: a heading line followed by its detail lines."""
    entries: list[list[str]] = []
    cur: list[str] = []
    for raw in section.splitlines():
        line = raw.strip()
        if not line:
            if len(cur) >= 2:
                entries.append(cur)
                cur = []
            continue
        is_bullet = line[0] in BULLET
        clean = line.lstrip(BULLET + " ").strip()
        heading = not is_bullet and len(clean) <= 100 and (clean[:1].isupper() or clean[:1].isdigit()) and not clean.endswith(".")
        if heading and len(cur) >= 2:
            entries.append(cur)
            cur = []
        if clean:
            cur.append(clean)
    if cur:
        entries.append(cur)
    return entries[:12]


def _techs(text: str, skill_names: list[str]) -> list[str]:
    low = text.lower()
    return [n for n in skill_names if re.search(rf"(?<![\w+#.]){re.escape(n.lower())}(?![\w+#])", low)][:12]


def _domain(techs: list[str], name_to_id: dict[str, str]) -> str:
    counts: dict[str, int] = {}
    cats = skill_categories()
    for t in techs:
        d = DOMAINS.get(cats.get(name_to_id.get(t, ""), ""))
        if d:
            counts[d] = counts.get(d, 0) + 1
    return max(counts, key=counts.get) if counts else "General"  # type: ignore[arg-type]


def derive(result: ResumeResult) -> dict[str, Any]:
    """Structured evidence for matching. Built from the masked sections, so no contact details are kept."""
    skills = result.skills or []
    names = [s.get("name", "") for s in skills if s.get("name")]
    name_to_id = {s.get("name", ""): s.get("skill_id", "") for s in skills}
    by_group: dict[str, list[str]] = {}
    for s in skills:
        by_group.setdefault(skill_group(s.get("skill_id", "")), []).append(s.get("name", ""))

    def items(section: str, kind: str) -> list[dict[str, Any]]:
        out = []
        for e in _entries(result.sections.get(section, "")):
            title = re.split(r"\s+[|–—]\s+", e[0])[0][:120]
            desc = " ".join(e[1:])[:600]
            techs = _techs(" ".join(e), names)
            item: dict[str, Any] = {"name" if kind == "project" else "title": title, "description": desc, "technologies": techs}
            if kind == "project":
                item["domain"] = _domain(techs, name_to_id)
            else:
                item["internship"] = bool(re.search(r"\bintern(ship)?\b", " ".join(e), re.I))
            out.append(item)
        return out

    certs = [ln.strip(BULLET + " ").strip() for ln in result.sections.get("certifications", "").splitlines()]
    return {
        "skills": names,
        "skills_by_category": by_group,
        "projects": items("projects", "project"),
        "experience": items("experience", "experience"),
        "certifications": [c[:160] for c in certs if len(c) > 3][:10],
        "years_experience": result.years_experience,
    }


def relevance(enc: Any, cal: Any, texts: list[str], targets: list[np.ndarray]) -> float | None:
    """Best calibrated similarity between any evidence text and the JD (responsibilities or whole JD)."""
    texts = [t for t in texts if t.strip()][:10]
    if not texts:
        return None
    vecs = np.asarray(enc.encode(texts), dtype=np.float32)
    vecs /= np.linalg.norm(vecs, axis=1, keepdims=True) + 1e-9
    best = -1.0
    for t in targets:
        tv = np.asarray(t, dtype=np.float32)
        tv = tv / (np.linalg.norm(tv) + 1e-9)
        best = max(best, float((vecs @ tv).max()))
    return float(cal.doc(best))
