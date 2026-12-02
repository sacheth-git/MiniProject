"""Job description analysis for placement drives.

Extracts company and role details, academic eligibility criteria and technical requirements from a JD.
Rule-based and conservative: a value is reported only when the JD states it. Anything absent or ambiguous
(for example two different CGPA cutoffs) is returned as None and listed under `unspecified`, never guessed.
Technical skills reuse the existing extractor (extract_drive_skills), split into required and preferred.
"""

from __future__ import annotations

import json
import re
from datetime import date
from functools import lru_cache
from typing import Any

from app.campus.drives import extract_drive_skills
from app.core.config import BACKEND_DIR

# ----- branches -----------------------------------------------------------------------------------------------

# (code, patterns). Long names match case-insensitively; short acronyms only in capitals, so "it"/"me" in prose
# never count as branches.
BRANCHES: list[tuple[str, list[str], list[str]]] = [
    ("AIML", [r"artificial intelligence\s*(?:and|&)\s*machine learning"], [r"AI\s*&\s*ML", r"AI\s*/\s*ML", r"AIML", r"AI-ML"]),
    ("AIDS", [r"artificial intelligence\s*(?:and|&)\s*data science"], [r"AI\s*&\s*DS", r"AIDS", r"AI-DS"]),
    ("CSE", [r"computer science(?:\s*(?:and|&)\s*engineering)?", r"computer engineering"], [r"CSE", r"CS"]),
    ("ISE", [r"information science(?:\s*(?:and|&)\s*engineering)?"], [r"ISE", r"IS"]),
    ("IT", [r"information technology"], [r"IT"]),
    ("ECE", [r"electronics\s*(?:and|&)\s*communication(?:\s*engineering)?"], [r"ECE", r"EC"]),
    ("EEE", [r"electrical\s*(?:and|&)\s*electronics(?:\s*engineering)?", r"electrical engineering"], [r"EEE", r"EE"]),
    ("EIE", [r"electronics\s*(?:and|&)\s*instrumentation"], [r"EIE"]),
    ("MECH", [r"mechanical(?:\s*engineering)?"], [r"MECH", r"ME"]),
    ("CIVIL", [r"civil(?:\s*engineering)?"], [r"CIVIL"]),
    ("CHE", [r"chemical engineering"], [r"CHE"]),
    ("BT", [r"biotechnology"], [r"BT"]),
    ("MCA", [r"master of computer applications"], [r"MCA"]),
]
BRANCH_CONTEXT = re.compile(r"branch|stream|discipline|department|B\.?\s?E\b|B\.?\s?Tech|M\.?\s?Tech|degree|eligib|engineering|graduat", re.I)
ALL_BRANCHES = re.compile(r"\b(all|any)\s+(?:engineering\s+)?(branches|streams|disciplines|departments)\b", re.I)

# ----- dates --------------------------------------------------------------------------------------------------

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
DEADLINE_LINE = re.compile(
    r"(?:last\s+date(?:\s+to\s+(?:apply|register))?|deadline|apply\s+(?:by|before)|registration\s+closes|closing\s+date)"
    r"\s*(?:is|:|-|on)?\s*(.{0,40})", re.I)

ROLE_WORDS = re.compile(
    r"\b(engineer|developer|analyst|intern|scientist|manager|associate|trainee|designer|consultant|specialist|architect|"
    r"administrator|programmer|tester|executive|officer|lead|technician)\b", re.I)


def _lines(text: str) -> list[str]:
    return [ln.strip(" \t-•*·") for ln in text.splitlines() if ln.strip()]


def _sentences(text: str) -> list[str]:
    out: list[str] = []
    for ln in _lines(text):
        out += [s.strip() for s in re.split(r"(?<=[.;])\s+", ln) if s.strip()]
    return out


def _field(text: str, labels: str) -> str | None:
    m = re.search(rf"^\s*[-•*]?\s*(?:{labels})\s*[:\-–]\s*(.+?)\s*$", text, re.I | re.M)
    return m.group(1).strip() if m and m.group(1).strip() else None


def parse_date(s: str) -> date | None:
    s = s.strip()
    m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", s)
    if m:
        y, mo, d = map(int, m.groups())
        return _safe_date(y, mo, d)
    m = re.search(r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})\b", s)  # day first (India)
    if m:
        d, mo, y = map(int, m.groups())
        return _safe_date(y + 2000 if y < 100 else y, mo, d)
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?([A-Za-z]{3,9})\.?,?\s+(\d{4})\b", s)
    if m and m.group(2)[:3].lower() in MONTHS:
        return _safe_date(int(m.group(3)), MONTHS[m.group(2)[:3].lower()], int(m.group(1)))
    m = re.search(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", s)
    if m and m.group(1)[:3].lower() in MONTHS:
        return _safe_date(int(m.group(3)), MONTHS[m.group(1)[:3].lower()], int(m.group(2)))
    return None


def _safe_date(y: int, mo: int, d: int) -> date | None:
    try:
        return date(y, mo, d)
    except ValueError:
        return None


# ----- company / role / location / deadline --------------------------------------------------------------------

def _company(text: str) -> str | None:
    v = _field(text, r"company(?:\s+name)?|organi[sz]ation|employer|recruiter")
    if v:
        return v[:200]
    head = "\n".join(_lines(text)[:4])
    m = re.search(r"\bat[ \t]+([A-Z][\w&.\-]*(?:[ \t]+[A-Z][\w&.\-]*){0,3})", head)
    if m:
        return m.group(1).strip(" .,")
    m = re.search(r"([A-Z][\w&.\-]*(?:[ \t]+[A-Z][\w&.\-]*){0,3})[ \t]+is[ \t]+(?:hiring|looking[ \t]+for|seeking|inviting)", text)
    if m:
        return m.group(1).strip()
    m = re.search(r"^[ \t]*About[ \t]+(?:the[ \t]+company[ \t]*[:\-–][ \t]*)?([A-Z][\w&.\-]*(?:[ \t]+[A-Z][\w&.\-]*){0,3})[ \t]*:?[ \t]*$", text, re.M)
    if m and m.group(1).lower() not in {"the company", "us", "the role", "the job"}:
        return m.group(1).strip()
    return None


def _title(text: str, company: str | None) -> str | None:
    v = _field(text, r"job\s+title|title|position|designation|job\s+role|role|profile|opening")
    if v:
        return v[:200]
    m = re.search(r"\b(?:hiring|looking[ \t]+for|seeking|opening[ \t]+for)[ \t]+(?:an?[ \t]+)?((?:[A-Z][\w/&+\-]*[ \t]+){0,4}?"
                  r"(?:Engineer|Developer|Analyst|Intern|Scientist|Manager|Associate|Trainee|Designer|Consultant|Specialist|"
                  r"Architect|Administrator|Programmer|Tester|Executive|Officer|Lead|Technician)s?)\b", text)
    if m:
        return m.group(1).strip()
    for ln in _lines(text)[:3]:
        if len(ln) <= 90 and ROLE_WORDS.search(ln):
            if company and f" at {company}" in ln:
                return ln.split(f" at {company}")[0].strip(" -–:")
            return ln.strip(" -–:")
    return None


def _deadline(text: str) -> date | None:
    for m in DEADLINE_LINE.finditer(text):
        d = parse_date(m.group(1))
        if d:
            return d
    return None


# ----- academic criteria ---------------------------------------------------------------------------------------

def _cgpa(text: str) -> tuple[float | None, bool]:
    vals: set[float] = set()
    for m in re.finditer(
        r"\b(?:CGPA|CPI|GPA)\b\s*(?:of\s*)?(?:>=|≥|=>|:|-|–|minimum|min\.?|at\s+least|of|above|\s)*\s*(\d{1,2}(?:\.\d{1,2})?)", text, re.I):
        vals.add(float(m.group(1)))
    for m in re.finditer(r"\b(\d{1,2}(?:\.\d{1,2})?)\s*(?:/\s*10\s*)?(?:CGPA|CPI|GPA)\b", text, re.I):
        vals.add(float(m.group(1)))
    vals = {v for v in vals if 4.0 <= v <= 10.0}
    if len(vals) == 1:
        return vals.pop(), False
    return None, len(vals) > 1  # ambiguous when the JD states different values


def _branches(text: str) -> tuple[list[str] | None, bool]:
    found: list[str] = []
    any_branch = False
    for sent in _sentences(text):
        if ALL_BRANCHES.search(sent):
            any_branch = True
        if not BRANCH_CONTEXT.search(sent):
            continue
        for code, long_pats, short_pats in BRANCHES:
            hit = any(re.search(rf"\b{p}\b", sent, re.I) for p in long_pats) or any(
                re.search(rf"(?<![A-Za-z]){p}(?![A-Za-z])", sent) for p in short_pats)
            if hit and code not in found:
                found.append(code)
    if found:
        return found, False
    return None, any_branch  # "all branches" -> explicitly no restriction


def _years(text: str) -> list[int] | None:
    years: list[int] = []
    pats = [
        r"(?:batch|year\s+of\s+passing|passing[\s-]?out(?:\s+year)?|graduation\s+year|graduating(?:\s+in)?|YOP|pass[\s-]?outs?)"
        r"\s*(?:is|:|-|–|of|in)?\s*((?:20\d{2})(?:\s*(?:/|,|&|and|or)\s*20\d{2})*)",
        r"\b((?:20\d{2})(?:\s*(?:/|,|&|and|or)\s*20\d{2})*)\s*(?:batch|pass(?:ing)?[\s-]?outs?|graduates)\b",
    ]
    for p in pats:
        for m in re.finditer(p, text, re.I):
            for y in re.findall(r"20\d{2}", m.group(1)):
                if int(y) not in years:
                    years.append(int(y))
    return sorted(years) or None


def _backlogs(text: str) -> tuple[int | None, int | None]:
    active: int | None = None
    history: int | None = None
    if re.search(r"no\s+(?:history\s+of\s+(?:any\s+)?backlogs?|backlog\s+history)|zero\s+backlog\s+history", text, re.I):
        history = 0
    if re.search(r"\b(?:no|zero|nil)\s+(?:active\s+|standing\s+|current\s+|live\s+|pending\s+)?backlogs?\b(?!\s+history)", text, re.I) and \
            not re.search(r"no\s+history\s+of\s+backlogs?", text, re.I):
        active = 0
    m = re.search(r"(?:max(?:imum)?|up\s*to|not\s+more\s+than|at\s+most|<=|≤)\s*(\d)\s*(?:active\s+)?backlogs?", text, re.I) or \
        re.search(r"\b(\d)\s*(?:active\s+)?backlogs?\s*(?:allowed|permitted|accepted)", text, re.I)
    if m:
        active = int(m.group(1))
    return active, history


TENTH = re.compile(r"\b(?:10th|tenth|SSLC|SSC|class\s*(?:x|10)|X\s*(?:th|std))\b", re.I)
TWELFTH = re.compile(r"\b(?:12th|twelfth|PUC|HSC|intermediate|class\s*(?:xii|12)|XII|diploma)\b", re.I)


def _school_marks(text: str) -> tuple[float | None, float | None]:
    tenth = twelfth = None
    for sent in _sentences(text):
        pcts = [float(p) for p in re.findall(r"(\d{2}(?:\.\d+)?)\s*%", sent) if 30 <= float(p) <= 100]
        if not pcts:
            continue
        t, w = TENTH.search(sent), TWELFTH.search(sent)
        if t and w and len(pcts) >= 2:
            first_is_tenth = t.start() < w.start()
            tenth, twelfth = (pcts[0], pcts[1]) if first_is_tenth else (pcts[1], pcts[0])
        elif t or w:
            if t:
                tenth = pcts[0]
            if w:
                twelfth = pcts[0]
    return tenth, twelfth


OTHER_ACADEMIC = re.compile(
    r"\b(gap|aggregate|percentage|degree|B\.?\s?E\b|B\.?\s?Tech|M\.?\s?Tech|MCA|M\.?\s?Sc|B\.?\s?Sc|graduation|"
    r"diploma|education|full[\s-]?time\s+course|regular\s+course|semester|arrears?)\b", re.I)


def _other_conditions(text: str, used: list[str]) -> list[str]:
    out: list[str] = []
    for sent in _sentences(text):
        if len(sent) > 240 or not OTHER_ACADEMIC.search(sent):
            continue
        if not re.search(r"eligib|criteria|must|should|required|mandatory|minimum|only|allowed|no\s", sent, re.I):
            continue
        if any(u and u in sent for u in used):
            continue
        if sent not in out:
            out.append(sent)
    return out[:8]


# ----- skills --------------------------------------------------------------------------------------------------

GROUPS = {
    "programming_languages": "Programming languages",
    "web_backend": "Frameworks", "web_frontend": "Frameworks", "mobile": "Frameworks",
    "ml_libraries": "Libraries",
    "databases": "Databases",
    "ml_ai": "Machine learning and AI",
    "cloud": "Cloud platforms",
    "devops": "Tools and technologies", "testing_qa": "Tools and technologies", "business_tools": "Tools and technologies",
    "analytics_bi": "Tools and technologies", "data_engineering": "Tools and technologies",
    "networking_systems": "Tools and technologies", "security": "Tools and technologies",
    "embedded_electronics": "Domain skills", "mechanical_civil": "Domain skills",
    "soft_skills": "Soft skills",
}


@lru_cache(maxsize=1)
def skill_categories() -> dict[str, str]:
    path = BACKEND_DIR / "data" / "taxonomy" / "skills.json"
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {i["id"]: i.get("category", "") for i in items}


def skill_group(skill_id: str) -> str:
    return GROUPS.get(skill_categories().get(skill_id, ""), "Other skills")


# ----- entry point ---------------------------------------------------------------------------------------------

def analyze_jd(text: str) -> dict[str, Any]:
    text = text.replace("\r\n", "\n")
    company = _company(text)
    title = _title(text, company)
    location = _field(text, r"(?:job\s+|work\s+)?location|place\s+of\s+(?:posting|work)|based\s+in|work\s+from")
    deadline = _deadline(text)
    cgpa, cgpa_ambiguous = _cgpa(text)
    branches, all_branches = _branches(text)
    years = _years(text)
    active, history = _backlogs(text)
    tenth, twelfth = _school_marks(text)

    skills = extract_drive_skills(text)
    required = [{**s, "group": skill_group(s["skill_id"])} for s in skills if s["type"] == "required"]
    preferred = [{**s, "group": skill_group(s["skill_id"])} for s in skills if s["type"] != "required"]
    groups: dict[str, dict[str, list[str]]] = {}
    for kind, items in (("required", required), ("preferred", preferred)):
        for s in items:
            groups.setdefault(s["group"], {"required": [], "preferred": []})[kind].append(s["name"])

    academic = {
        "min_cgpa": cgpa, "branches": branches, "graduation_years": years, "max_active_backlogs": active,
        "max_history_backlogs": history, "min_tenth": tenth, "min_twelfth": twelfth,
    }
    labels = {
        "min_cgpa": "Minimum CGPA", "branches": "Accepted branches", "graduation_years": "Graduation year",
        "max_active_backlogs": "Active backlogs", "max_history_backlogs": "Backlog history",
        "min_tenth": "10th %", "min_twelfth": "12th / diploma %",
    }
    notes: list[str] = []
    if cgpa_ambiguous:
        notes.append("The JD mentions more than one CGPA value; set the cutoff yourself.")
    if all_branches:
        notes.append("The JD says all branches are eligible.")
    used = [v for v in (location, title, company) if v]
    other = _other_conditions(text, used)
    return {
        "company": company,
        "role": title,
        "job_title": title,
        "location": location[:200] if location else None,
        "deadline": deadline.isoformat() if deadline else None,
        "description": text.strip(),
        "academic": {**academic, "other_conditions": other},
        "unspecified": [labels[k] for k, v in academic.items() if v is None],
        "notes": notes,
        "skills": {"required": required, "preferred": preferred},
        "skill_groups": groups,
        # Ready to apply as the drive's eligibility rules (only criteria the JD states).
        "rules": {
            "allowed_branches": branches or [], "batch_years": years or [], "min_cgpa": cgpa,
            "max_active_backlogs": active, "max_history_backlogs": history, "min_tenth": tenth, "min_twelfth": twelfth,
        },
    }
