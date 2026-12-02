import { API_BASE, ApiError } from "./api";
import { getTokens, refreshTokens } from "./session";

/** Authenticated fetch for the TPO API (JSON in/out). */
async function call<T>(path: string, init?: RequestInit, retried = false): Promise<T> {
  const headers = new Headers(init?.headers);
  const t = getTokens();
  if (t) headers.set("Authorization", `Bearer ${t.access_token}`);
  const res = await fetch(`${API_BASE}${path}`, { ...init, headers });
  if (res.status === 401 && !retried && t && (await refreshTokens(API_BASE))) return call<T>(path, init, true);
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const body = await res.json();
      msg = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
    } catch {
      /* non-JSON */
    }
    throw new ApiError(res.status, msg);
  }
  return res.status === 204 ? (undefined as T) : ((await res.json()) as T);
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

/** Download an authenticated file (exports, credentials) via a blob URL. */
export async function download(path: string, fallbackName: string): Promise<void> {
  const t = getTokens();
  const res = await fetch(`${API_BASE}${path}`, { headers: t ? { Authorization: `Bearer ${t.access_token}` } : {} });
  if (!res.ok) {
    let msg = res.statusText;
    try {
      msg = (await res.json()).detail ?? msg;
    } catch {
      /* binary */
    }
    throw new ApiError(res.status, msg);
  }
  const name = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") ?? "")?.[1] ?? fallbackName;
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export interface DriveSkill {
  skill_id: string;
  name: string;
  type: "required" | "preferred";
  weight: number;
  evidence?: string;
}

export interface Rules {
  allowed_branches: string[];
  batch_years: number[];
  min_cgpa: number | null;
  max_active_backlogs: number | null;
  max_history_backlogs: number | null;
  min_tenth: number | null;
  min_twelfth: number | null;
  custom_rules: { field: string; op: string; value: number | string; label?: string }[];
}

export interface Drive {
  id: string;
  company: string;
  role: string;
  job_type: "internship" | "fte" | "intern+ppo";
  jd_text: string;
  jd_filename: string | null;
  skills: DriveSkill[];
  ctc_lpa: number | null;
  stipend_month: number | null;
  location: string | null;
  rounds: string[];
  deadline: string | null;
  status: "draft" | "open" | "closed" | "completed";
  category: "regular" | "dream";
  rules: Rules;
  created_at: string;
  updated_at: string;
  counts: { applied?: number; shortlisted?: number };
}

export type DriveInput = Omit<Drive, "id" | "jd_filename" | "created_at" | "updated_at" | "counts">;

export interface EligibilityStudent {
  user_id: string;
  roll_no: string | null;
  name: string;
  branch: string | null;
  batch_year: number | null;
  cgpa: number | null;
  placed_status: string;
  has_resume: boolean;
  eligible: boolean;
  reasons: string[];
}

export interface EligibilityResult {
  rules: Rules;
  total: number;
  eligible: number;
  reason_counts: Record<string, number>;
  students: EligibilityStudent[];
}

export interface ShortlistRow {
  rank: number | null;
  user_id: string;
  roll_no: string | null;
  name: string | null;
  email: string | null;
  branch: string | null;
  batch_year: number | null;
  cgpa: number | null;
  match_percent: number | null;
  skill_percent: number | null;
  matched_skills: string[];
  missing_required: string[];
  placed_status: string;
  stage: string | null;
  applied: boolean;
  shortlisted: boolean;
  has_resume: boolean;
}

export interface Shortlist {
  drive_id: string;
  blind: boolean;
  note: string;
  rows: ShortlistRow[];
  shortlisted: number;
  changed?: number;
}

export interface StudentExplain {
  user_id: string;
  roll_no: string | null;
  name: string | null;
  eligible: boolean;
  reasons: string[];
  rank: number | null;
  has_resume: boolean;
  explanation?: import("./types").Explanation;
}

export interface ImportRow {
  line: number;
  roll_no: string;
  name: string;
  email: string;
  branch: string;
  batch: number | null;
  cgpa: number | null;
  has_resume: boolean;
  action: "create" | "update";
  status: "ok" | "warning" | "error";
  errors: string[];
  warnings: string[];
}

export interface ImportPreview {
  job_id: string;
  total: number;
  ok: number;
  warnings: number;
  errors: number;
  creates: number;
  updates: number;
  with_resume: number;
  rows: ImportRow[];
}

export interface ImportStatus {
  job_id: string;
  status: "preview" | "running" | "done" | "failed";
  total: number;
  done: number;
  created: number;
  updated: number;
  resumes_parsed: number;
  errors: { line: number; roll_no: string; error: string }[];
  message: string;
  credentials_available: boolean;
}

export interface AuditItem {
  id: number;
  actor_email: string;
  action: string;
  entity: string;
  entity_id: string | null;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
  at: string;
}

export interface Policy {
  one_offer_rule: boolean;
  dream_multiplier: number;
  block_after_accept: boolean;
}

export const tpo = {
  drives: () => call<Drive[]>("/tpo/drives"),
  drive: (id: string) => call<Drive>(`/tpo/drives/${id}`),
  createDrive: (d: Partial<DriveInput>) => call<Drive>("/tpo/drives", json("POST", d)),
  updateDrive: (id: string, d: Partial<DriveInput> & { reextract_skills?: boolean }) => call<Drive>(`/tpo/drives/${id}`, json("PUT", d)),
  deleteDrive: (id: string) => call<void>(`/tpo/drives/${id}`, { method: "DELETE" }),
  extractJd: (file: File | null, text: string | null) => {
    const fd = new FormData();
    if (file) fd.append("file", file);
    if (text) fd.append("text", text);
    return call<{ text: string; skills: DriveSkill[]; filename: string | null }>("/tpo/drives/extract-jd", { method: "POST", body: fd });
  },
  eligibility: (id: string) => call<EligibilityResult>(`/tpo/drives/${id}/eligibility`),
  setRules: (id: string, r: Rules) => call<EligibilityResult>(`/tpo/drives/${id}/eligibility`, json("PUT", r)),
  shortlist: (id: string, blind: boolean) => call<Shortlist>(`/tpo/drives/${id}/shortlist?blind=${blind}`),
  select: (id: string, body: { mode: "top" | "threshold" | "manual"; n?: number; min_score?: number; add?: string[]; remove?: string[]; replace?: boolean }) =>
    call<Shortlist>(`/tpo/drives/${id}/shortlist`, json("POST", body)),
  explain: (id: string, uid: string, blind: boolean) => call<StudentExplain>(`/tpo/drives/${id}/students/${uid}/explain?blind=${blind}`),
  importPreview: (csv: File, zip: File | null) => {
    const fd = new FormData();
    fd.append("csv_file", csv);
    if (zip) fd.append("resumes_zip", zip);
    return call<ImportPreview>("/tpo/students/import/preview", { method: "POST", body: fd });
  },
  importCommit: (jobId: string) => call<ImportStatus>(`/tpo/students/import/${jobId}/commit`, { method: "POST" }),
  importStatus: (jobId: string) => call<ImportStatus>(`/tpo/students/import/${jobId}`),
  audit: (q: Record<string, string | number>) =>
    call<{ total: number; items: AuditItem[] }>(`/tpo/audit?${new URLSearchParams(Object.entries(q).filter(([, v]) => v !== "").map(([k, v]) => [k, String(v)]))}`),
  policy: () => call<Policy>("/tpo/settings/policy"),
  setPolicy: (p: Policy) => call<Policy>("/tpo/settings/policy", json("PUT", p)),
};

// ---------------- rounds & offers (TPO) ----------------
export interface StageCard {
  application_id: number;
  student_id: string;
  roll_no: string | null;
  name: string | null;
  branch: string | null;
  cgpa: number | null;
  stage: string;
  source: string;
  match_percent: number | null;
  history: { stage: string; at: string; by: string; note?: string }[];
  notes: string;
}

export interface StageBoard {
  stages: string[];
  columns: Record<string, StageCard[]>;
  moved?: number;
}

export interface OfferRow {
  id: number;
  drive_id: string;
  company: string;
  role: string;
  student_id: string;
  roll_no: string | null;
  name: string;
  branch: string | null;
  ctc_lpa: number;
  status: "pending" | "accepted" | "declined";
  note: string;
  created_at: string;
  decided_at: string | null;
}

export const rounds = {
  board: (id: string) => call<StageBoard>(`/tpo/drives/${id}/stages`),
  move: (id: string, student_ids: string[], stage: string, note = "") =>
    call<StageBoard>(`/tpo/drives/${id}/stages`, json("POST", { student_ids, stage, note })),
  results: (id: string, round_name: string, file: File) => {
    const fd = new FormData();
    fd.append("round_name", round_name);
    fd.append("file", file);
    return call<{ round: string; next_stage: string; passed: number; failed: number; problems: string[] }>(`/tpo/drives/${id}/stages/results`, { method: "POST", body: fd });
  },
  offers: (driveId?: string) => call<OfferRow[]>(`/tpo/offers${driveId ? `?drive_id=${driveId}` : ""}`),
  offer: (drive_id: string, student_id: string, ctc_lpa?: number) => call<OfferRow>("/tpo/offers", json("POST", { drive_id, student_id, ctc_lpa })),
  decide: (offerId: number, status: "accepted" | "declined") => call<OfferRow>(`/tpo/offers/${offerId}`, json("PATCH", { status })),
};

// ---------------- student campus ----------------
export interface CampusDrive {
  id: string;
  company: string;
  role: string;
  job_type: Drive["job_type"];
  ctc_lpa: number | null;
  stipend_month: number | null;
  location: string | null;
  category: "regular" | "dream";
  status: Drive["status"];
  deadline: string | null;
  deadline_passed: boolean;
  rounds: string[];
  eligible: boolean;
  reasons: string[];
  match_percent: number | null;
  matched_skills: string[];
  missing_required: string[];
  missing_preferred: string[];
  stage: string | null;
  applied: boolean;
  offer: { id: number; ctc_lpa: number; status: "pending" | "accepted" | "declined" } | null;
}

export interface CampusDriveDetail extends CampusDrive {
  jd_text: string;
  stages: string[];
  timeline: { stage: string; at: string; by: string; note?: string }[];
  explanation: import("./types").Explanation | null;
}

export interface Readiness {
  score: number;
  match: number | null;
  completeness: number;
  ats: number;
  drives_considered: number;
  checks: { profile: { label: string; ok: boolean; fix: string }[]; resume: { label: string; ok: boolean; fix: string }[] };
  actions: { kind: string; text: string }[];
  weights: Record<string, number>;
}

export interface NotificationItem {
  id: number;
  kind: string;
  title: string;
  body: string;
  link: string | null;
  read: boolean;
  created_at: string;
}

export interface TrackerItem {
  kind: "campus" | "open_market";
  source_label: string;
  id: string;
  title: string;
  company: string;
  stage: string;
  updated_at: string;
  link: string | null;
  apply_url: string | null;
  final: boolean;
}

export const campus = {
  drives: () => call<CampusDrive[]>("/student/drives"),
  drive: (id: string) => call<CampusDriveDetail>(`/student/drives/${id}`),
  apply: (id: string) => call<CampusDriveDetail>(`/student/drives/${id}/apply`, { method: "POST" }),
  withdraw: (id: string) => call<CampusDriveDetail>(`/student/drives/${id}/withdraw`, { method: "POST" }),
  decide: (offerId: number, decision: "accept" | "decline") => call<CampusDriveDetail>(`/student/offers/${offerId}/${decision}`, { method: "POST" }),
  readiness: () => call<Readiness>("/student/readiness"),
  notifications: () => call<{ unread: number; items: NotificationItem[] }>("/student/notifications"),
  markRead: (ids?: number[]) => call<{ marked: number }>("/student/notifications/read", json("POST", ids ?? [])),
  tracker: () => call<TrackerItem[]>("/student/tracker"),
  invitations: () => call<Invitation[]>("/student/invitations"),
  respondInvitation: (driveId: string, action: "apply" | "decline") =>
    call<{ drive_id: string; response: string }>(`/student/invitations/${driveId}/respond`, json("POST", { action })),
};

// ---------------- placement outreach (JD -> filter -> resumes -> approval -> invitations) ----------------

export interface JdSkill extends DriveSkill { group: string }
export interface JdAnalysis {
  company: string | null;
  role: string | null;
  job_title: string | null;
  location: string | null;
  deadline: string | null;
  description: string;
  academic: {
    min_cgpa: number | null; branches: string[] | null; graduation_years: number[] | null; max_active_backlogs: number | null;
    max_history_backlogs: number | null; min_tenth: number | null; min_twelfth: number | null; other_conditions: string[];
  };
  unspecified: string[];
  notes: string[];
  skills: { required: JdSkill[]; preferred: JdSkill[] };
  skill_groups: Record<string, { required: string[]; preferred: string[] }>;
  rules: Omit<Rules, "custom_rules">;
  filename: string | null;
}

export type StepState = "done" | "running" | "todo" | "pending" | "failed" | "cancelled" | "skipped";
export interface OutreachSummary {
  id: string;
  drive_id: string;
  company: string;
  role: string;
  drive_status: string | null;
  status: "filtered" | "processing" | "matched" | "approved" | "dispatching" | "dispatched" | "cancelled" | "failed";
  message: string;
  stats: Partial<Record<
    "total" | "eligible" | "ineligible" | "needs_verification" | "resumes_total" | "resumes_done" | "processed" | "missing" |
    "failed" | "high" | "medium" | "low" | "included" | "already_invited" | "emails_sent" | "emails_failed", number>>;
  high_cutoff: number;
  medium_cutoff: number;
  include_bands: ("high" | "medium" | "low")[];
  auto_remind: boolean;
  steps: { key: string; label: string; state: StepState; detail?: string | null }[];
  responses: { applied: number; declined: number; none: number };
  provider_configured: boolean;
  created_at: string;
  processed_at: string | null;
  approved_at: string | null;
  dispatched_at: string | null;
}
export interface OutreachRow {
  rank: number;
  student_id: string;
  name: string;
  email: string;
  roll_no?: string | null;
  branch?: string | null;
  batch_year?: number | null;
  cgpa?: number | null;
  active_backlogs?: number | null;
  academic_status: "eligible" | "ineligible" | "needs_verification";
  academic_reasons: string[];
  resume_status: "pending" | "processed" | "missing" | "failed" | "password_protected" | "unsupported" | "skipped";
  resume_error: string;
  suitability: number | null;
  band: "high" | "medium" | "low" | null;
  required_match_pct: number | null;
  preferred_match_pct: number | null;
  project_relevance: number | null;
  experience_relevance: number | null;
  matched_required: string[];
  missing_required: string[];
  projects: string[];
  internships: number;
  included: boolean;
  email_status: "not_sent" | "sent" | "failed";
  email_error: string;
  email_sent_at: string | null;
  reminders_sent: number;
  response: "none" | "applied" | "declined";
  responded_at: string | null;
}
export interface OutreachPreview {
  recipients: number;
  samples: { to: string; name: string; subject: string; body: string }[];
  provider_configured: boolean;
  subject_template: string;
  body_template: string;
  placeholders: string[];
}
export interface Invitation {
  drive_id: string;
  company: string;
  role: string;
  deadline: string | null;
  invited_at: string;
  response: "none" | "applied" | "declined";
  responded_at: string | null;
}
export type OutreachView = "all" | "eligible" | "ineligible" | "needs_verification" | "final" | "high" | "medium" | "other" | "missing" | "failed" | "invited";

export const outreach = {
  analyzeJd: (file: File | null, text: string | null) => {
    const fd = new FormData();
    if (file) fd.append("file", file);
    if (text) fd.append("text", text);
    return call<JdAnalysis>("/tpo/jd/analyze", { method: "POST", body: fd });
  },
  latest: (driveId: string) => call<OutreachSummary | null>(`/tpo/drives/${driveId}/outreach`),
  start: (driveId: string, requirements: Record<string, unknown> | null) =>
    call<OutreachSummary>(`/tpo/drives/${driveId}/outreach`, json("POST", { requirements })),
  get: (id: string) => call<OutreachSummary>(`/tpo/outreach/${id}`),
  students: (id: string, view: OutreachView) => call<OutreachRow[]>(`/tpo/outreach/${id}/students?view=${view}`),
  process: (id: string) => call<OutreachSummary>(`/tpo/outreach/${id}/process`, { method: "POST" }),
  settings: (id: string, body: Partial<Pick<OutreachSummary, "high_cutoff" | "medium_cutoff" | "include_bands" | "auto_remind">> & { email_subject?: string; email_body?: string }) =>
    call<OutreachSummary>(`/tpo/outreach/${id}/settings`, json("PATCH", body)),
  include: (id: string, studentId: string, included: boolean) =>
    call<OutreachSummary>(`/tpo/outreach/${id}/students/${studentId}`, json("PATCH", { included })),
  preview: (id: string) => call<OutreachPreview>(`/tpo/outreach/${id}/preview`),
  approve: (id: string) => call<OutreachSummary>(`/tpo/outreach/${id}/approve`, { method: "POST" }),
  cancel: (id: string) => call<OutreachSummary>(`/tpo/outreach/${id}/cancel`, { method: "POST" }),
  dispatch: (id: string) => call<OutreachSummary>(`/tpo/outreach/${id}/dispatch`, { method: "POST" }),
  remind: (id: string) => call<{ sent: number; skipped: number }>(`/tpo/outreach/${id}/remind`, { method: "POST" }),
  resumePath: (id: string, studentId: string) => `/tpo/outreach/${id}/students/${studentId}/resume`,
};

// ---------------- analytics & share links (TPO) ----------------
export interface GroupRow { students: number; placed: number; offered: number; placed_pct: number; branch?: string; batch_year?: number | string }
export interface FunnelRow { drive_id: string; company: string; role: string; status: string; eligible: number; applied: number; shortlisted: number; offered: number; accepted: number }
export interface Summary {
  students: number; placed: number; offered: number; placed_pct: number; consent_given: number;
  drives: { total: number; open: number };
  ctc: { count: number; highest: number | null; median: number | null; average: number | null };
  by_branch: GroupRow[]; by_batch: GroupRow[];
  companies: { company: string; offers: number; accepted: number; avg_ctc: number }[];
  funnel: { total: Record<"eligible" | "applied" | "shortlisted" | "offered" | "accepted", number>; drives: FunnelRow[] };
}
export interface SkillGap {
  skills: { skill_id: string; name: string; drives: number }[];
  branches: string[];
  cells: { branch: string; skill_id: string; skill: string; missing_pct: number; students: number; drives_demanding: number }[];
  recommendations: { branch: string; skill: string; missing_pct: number; drives: number; students: number; text: string }[];
}
export interface UnplacedStudent {
  user_id: string; roll_no: string | null; name: string; branch: string | null; cgpa: number | null; has_resume: boolean;
  best_drives: { drive_id: string; company: string; role: string; match_percent: number }[];
}
export interface FairnessRow { group: string; eligible: number | null; suppressed: boolean; system_rate: number | null; actual_rate: number | null }
export interface Fairness {
  drives_used: number; min_group: number; note: string;
  gender: { rows: FairnessRow[]; system_parity: number | null; actual_parity: number | null };
  branch: { rows: FairnessRow[]; system_parity: number | null; actual_parity: number | null };
}
export interface ShareLinkInfo {
  id: number; token_hint: string; label: string; blind: boolean; columns: string[]; expires_at: string;
  revoked_at: string | null; views: number; last_viewed_at: string | null; created_at: string; token?: string; path?: string;
}
export interface SharedShortlist {
  institution: string; company: string; role: string; location: string | null; ctc_lpa: number | null; rounds: string[];
  blind: boolean; expires_at: string; columns: { key: string; label: string }[]; rows: Record<string, unknown>[];
}

export const analytics = {
  summary: () => call<Summary>("/tpo/analytics/summary"),
  skillGap: () => call<SkillGap>("/tpo/analytics/skill-gap"),
  unplaced: () => call<UnplacedStudent[]>("/tpo/analytics/unplaced"),
  unplacedJobs: (uid: string) => call<{ job_id: string; title: string; company: string; location: string | null; match_percent: number; apply_url: string }[]>(`/tpo/analytics/unplaced/${uid}/jobs`),
  fairness: () => call<Fairness>("/tpo/analytics/fairness"),
  shareLinks: (driveId: string) => call<ShareLinkInfo[]>(`/tpo/drives/${driveId}/share-links`),
  createShare: (driveId: string, body: { expires_in_days: number; blind: boolean; label: string; columns?: string[] }) =>
    call<ShareLinkInfo>(`/tpo/drives/${driveId}/share-link`, json("POST", body)),
  revokeShare: (id: number) => call<void>(`/tpo/share-links/${id}`, { method: "DELETE" }),
  shared: (token: string) => call<SharedShortlist>(`/share/${token}`),
};
