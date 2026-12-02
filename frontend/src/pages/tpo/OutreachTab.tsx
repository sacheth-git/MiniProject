import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Ban, Check, CircleAlert, Clock, FileText, Loader2, Mail, RotateCcw, Send } from "lucide-react";
import {
  download, outreach, type Drive, type OutreachRow, type OutreachSummary, type OutreachView, type StepState,
} from "../../lib/tpo";
import { DataTable, type Column } from "../../components/DataTable";
import { Chip, ErrorNote, Spinner } from "../../components/ui";

const pct = (x: number | null | undefined) => (x == null ? "–" : `${Math.round(x * 100)}%`);
const BAND: Record<string, { label: string; tone: "green" | "blue" | "slate" }> = {
  high: { label: "High", tone: "green" }, medium: { label: "Medium", tone: "blue" }, low: { label: "Low", tone: "slate" },
};
const BAND_LIST_LABEL = { high: "Highly suitable", medium: "Moderately suitable", low: "Other eligible" } as const;
const RESUME: Record<OutreachRow["resume_status"], { label: string; tone: "green" | "red" | "amber" | "slate" }> = {
  processed: { label: "Processed", tone: "green" }, missing: { label: "No resume", tone: "amber" },
  failed: { label: "Couldn't read", tone: "red" }, password_protected: { label: "Password protected", tone: "red" },
  unsupported: { label: "Unsupported file", tone: "red" }, pending: { label: "Waiting", tone: "slate" }, skipped: { label: "Not needed", tone: "slate" },
};
const ACADEMIC: Record<OutreachRow["academic_status"], { label: string; tone: "green" | "red" | "amber" }> = {
  eligible: { label: "Eligible", tone: "green" }, ineligible: { label: "Not eligible", tone: "red" },
  needs_verification: { label: "Check record", tone: "amber" },
};

/** Drive tab: JD-based academic filter -> resume matching -> TPO approval -> invitation emails -> responses. */
export function OutreachTab({ drive }: { drive: Drive }) {
  const qc = useQueryClient();
  const run = useQuery({
    queryKey: ["tpo", "outreach", drive.id],
    queryFn: () => outreach.latest(drive.id),
    refetchInterval: (q) => (["processing", "dispatching"].includes(q.state.data?.status ?? "") ? 2000 : false),
  });
  const start = useMutation({
    mutationFn: () => outreach.start(drive.id, {
      skills: drive.skills.map((s) => ({ name: s.name, type: s.type })), rules: drive.rules,
    }),
    onSuccess: (o) => qc.setQueryData(["tpo", "outreach", drive.id], o),
  });

  if (run.isLoading) return <Spinner />;
  if (run.error) return <ErrorNote error={run.error} />;
  const o = run.data;
  if (!o || o.status === "cancelled") {
    return <StartCard drive={drive} onStart={() => start.mutate()} busy={start.isPending} error={start.error} previous={o} />;
  }
  return <RunView o={o} drive={drive} onNewRun={() => start.mutate()} newRunBusy={start.isPending} newRunError={start.error} />;
}

function StartCard({ drive, onStart, busy, error, previous }: {
  drive: Drive; onStart: () => void; busy: boolean; error: unknown; previous?: OutreachSummary | null;
}) {
  const r = drive.rules;
  const rules = [
    r.min_cgpa != null && `CGPA at least ${r.min_cgpa}`,
    r.allowed_branches.length > 0 && `Branches: ${r.allowed_branches.join(", ")}`,
    r.batch_years.length > 0 && `Batch: ${r.batch_years.join(", ")}`,
    r.max_active_backlogs != null && `At most ${r.max_active_backlogs} active backlogs`,
    r.min_tenth != null && `10th at least ${r.min_tenth}%`,
    r.min_twelfth != null && `12th / diploma at least ${r.min_twelfth}%`,
  ].filter(Boolean) as string[];
  return (
    <section className="card space-y-4 p-5" aria-labelledby="ot-h">
      <div>
        <h2 id="ot-h" className="section-title">Find and invite suitable students</h2>
        <p className="mt-1 max-w-3xl text-sm muted">
          HireX checks every student's academic record against this drive's eligibility rules, then reads the resumes of
          eligible students only and matches their skills, projects and experience to the job description. You review the
          list, approve it, and only then are invitation emails sent.
        </p>
      </div>
      {previous?.status === "cancelled" && <p className="text-sm muted">The previous run was cancelled. No emails were sent from it.</p>}
      <div className="grid gap-4 md:grid-cols-2">
        <div>
          <h3 className="text-sm font-semibold">Eligibility rules used</h3>
          {rules.length ? (
            <ul className="mt-1 list-disc space-y-0.5 pl-5 text-sm">{rules.map((x) => <li key={x}>{x}</li>)}</ul>
          ) : (
            <p className="mt-1 text-sm muted">No rules set: every student who shared their profile is eligible.</p>
          )}
        </div>
        <div>
          <h3 className="text-sm font-semibold">Skills matched against resumes</h3>
          <p className="mt-1 text-sm">{drive.skills.length ? drive.skills.map((s) => s.name).join(", ") : <span className="muted">None yet</span>}</p>
        </div>
      </div>
      <p className="text-xs muted">
        To change these, <Link to={`/tpo/drives/${drive.id}/edit`} className="link">edit the drive</Link>. Student records and resumes are only read, never changed.
      </p>
      <button className="btn-primary" onClick={onStart} disabled={busy}>{busy ? "Checking records" : "Start: check academic eligibility"}</button>
      {error != null && <ErrorNote error={error} />}
    </section>
  );
}

function Stepper({ steps }: { steps: OutreachSummary["steps"] }) {
  const icon = (s: StepState) =>
    s === "done" ? <Check className="h-3.5 w-3.5" aria-hidden /> :
    s === "running" ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden /> :
    s === "failed" || s === "cancelled" ? <Ban className="h-3.5 w-3.5" aria-hidden /> :
    s === "pending" ? <Clock className="h-3.5 w-3.5" aria-hidden /> : null;
  const tone = (s: StepState) =>
    s === "done" ? "bg-emerald-600 text-white" : s === "running" ? "bg-brand-600 text-white" :
    s === "pending" ? "bg-amber-500 text-white" : s === "failed" || s === "cancelled" ? "bg-rose-600 text-white" :
    "bg-slate-200 text-slate-500 dark:bg-slate-800";
  const word: Record<StepState, string> = {
    done: "Completed", running: "In progress", pending: "Waiting for you", todo: "Not started", failed: "Failed", cancelled: "Cancelled", skipped: "Skipped",
  };
  return (
    <ol className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4" aria-label="Progress">
      {steps.map((s, i) => (
        <li key={s.key} className="flex items-start gap-2 rounded-lg border border-slate-200 p-2.5 dark:border-slate-800">
          <span className={`mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full text-[11px] font-semibold ${tone(s.state)}`}>{icon(s.state) ?? i + 1}</span>
          <span className="min-w-0 text-sm">
            <span className="block font-medium">{s.label}</span>
            <span className="block text-xs muted">{word[s.state]}{s.detail ? ` · ${s.detail}` : ""}</span>
          </span>
        </li>
      ))}
    </ol>
  );
}

function Tile({ label, value, tone }: { label: string; value: number | string | undefined; tone?: string }) {
  return (
    <div className="rounded-lg border border-slate-200 p-3 dark:border-slate-800">
      <dt className="text-xs muted">{label}</dt>
      <dd className={`mt-0.5 text-2xl font-semibold tabular-nums ${tone ?? ""}`}>{value ?? 0}</dd>
    </div>
  );
}

function RunView({ o, drive, onNewRun, newRunBusy, newRunError }: {
  o: OutreachSummary; drive: Drive; onNewRun: () => void; newRunBusy: boolean; newRunError: unknown;
}) {
  const qc = useQueryClient();
  const s = o.stats;
  const matched = !!o.processed_at;
  const set = (x: OutreachSummary) => {
    qc.setQueryData(["tpo", "outreach", drive.id], x);
    qc.invalidateQueries({ queryKey: ["tpo", "outreach-rows", o.id] });
  };
  const process = useMutation({ mutationFn: () => outreach.process(o.id), onSuccess: set });
  const [view, setView] = useState<OutreachView>(matched ? (o.status === "dispatched" ? "invited" : "final") : "eligible");

  return (
    <div className="space-y-5">
      <Stepper steps={o.steps} />
      {o.status === "failed" && o.message && <ErrorNote error={new Error(o.message)} />}

      <section className="card p-5" aria-labelledby="st1-h">
        <h2 id="st1-h" className="section-title">Stage 1 · Academic eligibility</h2>
        <dl className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Tile label="Registered students" value={s.total} />
          <Tile label="Eligible" value={s.eligible} tone="text-emerald-700 dark:text-emerald-400" />
          <Tile label="Not eligible" value={s.ineligible} />
          <Tile label="Check record" value={s.needs_verification} tone={s.needs_verification ? "text-amber-700 dark:text-amber-400" : ""} />
        </dl>
        {!!s.needs_verification && (
          <p className="mt-2 text-sm muted">"Check record" means part of the academic data is missing, so HireX can't decide. These students are not processed.</p>
        )}
        {(o.status === "filtered" || o.status === "failed") && (
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <button className="btn-primary" onClick={() => process.mutate()} disabled={process.isPending || !s.eligible}>
              <FileText className="h-4 w-4" aria-hidden /> {o.status === "failed" ? "Try resume processing again" : `Process resumes of ${s.eligible ?? 0} eligible students`}
            </button>
            <span className="text-sm muted">Only eligible students' resumes are read.</span>
          </div>
        )}
        {process.error != null && <div className="mt-3"><ErrorNote error={process.error} /></div>}
      </section>

      {(o.status === "processing" || matched) && (
        <section className="card p-5" aria-labelledby="st2-h">
          <h2 id="st2-h" className="section-title">Stage 2 · Resume matching</h2>
          {o.status === "processing" ? (
            <div className="mt-3">
              <p className="text-sm">Reading and matching resumes: {s.resumes_done ?? 0} of {s.resumes_total ?? 0}</p>
              <div className="mt-2 h-2 overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
                <div className="h-full rounded-full bg-brand-500 transition-[width]" style={{ width: `${s.resumes_total ? (100 * (s.resumes_done ?? 0)) / s.resumes_total : 0}%` }} />
              </div>
            </div>
          ) : (
            <dl className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-5">
              <Tile label="Highly suitable" value={s.high} tone="text-emerald-700 dark:text-emerald-400" />
              <Tile label="Moderately suitable" value={s.medium} />
              <Tile label="Other eligible" value={s.low} />
              <Tile label="No resume" value={s.missing} tone={s.missing ? "text-amber-700 dark:text-amber-400" : ""} />
              <Tile label="Couldn't read" value={s.failed} tone={s.failed ? "text-rose-700 dark:text-rose-400" : ""} />
            </dl>
          )}
          {o.status === "matched" && ((s.missing ?? 0) + (s.failed ?? 0) > 0) && (
            <button className="btn-secondary mt-3" onClick={() => process.mutate()} disabled={process.isPending}>
              <RotateCcw className="h-4 w-4" aria-hidden /> Re-check missing and unreadable resumes
            </button>
          )}
        </section>
      )}

      <StudentsTable o={o} view={view} setView={setView} onChange={set} />

      {o.status === "matched" && <ReviewPanel o={o} onChange={set} />}
      {o.status === "approved" && <DispatchPanel o={o} onChange={set} />}
      {(o.status === "dispatching" || o.status === "dispatched") && <ResponsesPanel o={o} onChange={set} />}
      {(o.status === "dispatched" || o.status === "failed") && (
        <div className="flex flex-wrap items-center gap-3">
          <button className="btn-secondary" onClick={onNewRun} disabled={newRunBusy}>Start a new run for this drive</button>
          <span className="text-xs muted">Students already invited to this drive are never emailed again.</span>
          {newRunError != null && <ErrorNote error={newRunError} />}
        </div>
      )}
    </div>
  );
}

function StudentsTable({ o, view, setView, onChange }: {
  o: OutreachSummary; view: OutreachView; setView: (v: OutreachView) => void; onChange: (x: OutreachSummary) => void;
}) {
  const matched = !!o.processed_at;
  const rows = useQuery({
    queryKey: ["tpo", "outreach-rows", o.id, view, o.status, o.stats.resumes_done, o.stats.included, o.stats.emails_sent],
    queryFn: () => outreach.students(o.id, view),
  });
  const include = useMutation({ mutationFn: (x: { id: string; on: boolean }) => outreach.include(o.id, x.id, x.on), onSuccess: onChange });
  const views: [OutreachView, string, number | undefined][] = matched
    ? [
        ...(o.status === "dispatched" || o.status === "dispatching" ? [["invited", "Invited", o.stats.emails_sent] as [OutreachView, string, number | undefined]] : []),
        ["final", "Final list", o.stats.included], ["high", "Highly suitable", o.stats.high], ["medium", "Moderately suitable", o.stats.medium],
        ["other", "Other eligible", o.stats.low], ["missing", "No resume", o.stats.missing], ["failed", "Couldn't read", o.stats.failed],
        ["ineligible", "Not eligible", o.stats.ineligible], ["needs_verification", "Check record", o.stats.needs_verification],
      ]
    : [["eligible", "Eligible", o.stats.eligible], ["ineligible", "Not eligible", o.stats.ineligible], ["needs_verification", "Check record", o.stats.needs_verification]];

  const academic: Column<OutreachRow>[] = [
    { key: "roll_no", header: "Roll no.", render: (r) => <span className="font-mono text-xs">{r.roll_no ?? "–"}</span> },
    { key: "name", header: "Student" },
    { key: "branch", header: "Branch" },
    { key: "cgpa", header: "CGPA", align: "right", render: (r) => r.cgpa?.toFixed(2) ?? "–" },
    { key: "active_backlogs", header: "Backlogs", align: "right" },
    { key: "academic_status", header: "Status", render: (r) => <Chip tone={ACADEMIC[r.academic_status].tone}>{ACADEMIC[r.academic_status].label}</Chip> },
    { key: "academic_reasons", header: "Reason", sortable: false, render: (r) => <span className="text-xs muted">{r.academic_reasons.join("; ") || "Meets all rules"}</span> },
  ];
  const match: Column<OutreachRow>[] = [
    { key: "rank", header: "#", align: "right" },
    { key: "name", header: "Student", render: (r) => <>{r.name}<span className="block font-mono text-xs muted">{r.roll_no ?? ""}</span></> },
    { key: "branch", header: "Branch" },
    { key: "cgpa", header: "CGPA", align: "right", render: (r) => r.cgpa?.toFixed(2) ?? "–" },
    { key: "suitability", header: "Match", align: "right", sortValue: (r) => r.suitability ?? -1,
      render: (r) => r.suitability == null ? "–" : <span className="inline-flex items-center gap-1.5"><span className="tabular-nums">{pct(r.suitability)}</span>{r.band && <Chip tone={BAND[r.band].tone}>{BAND[r.band].label}</Chip>}</span> },
    { key: "required_match_pct", header: "Required skills", align: "right", sortValue: (r) => r.required_match_pct ?? -1,
      render: (r) => r.required_match_pct == null ? "–" : `${r.required_match_pct}%` },
    { key: "skills", header: "Skill evidence", sortable: false, render: (r) => (
      <span className="flex flex-wrap gap-1">
        {r.matched_required.slice(0, 3).map((n) => <Chip key={n} tone="green">{n}</Chip>)}
        {r.missing_required.slice(0, 2).map((n) => <Chip key={n} tone="red">{n}</Chip>)}
      </span>
    ) },
    { key: "projects", header: "Projects", sortable: false, render: (r) => <span className="text-xs">{r.projects.length ? r.projects.join(", ") : <span className="muted">–</span>}{r.internships ? <span className="block muted">{r.internships} internship{r.internships > 1 ? "s" : ""}</span> : null}</span> },
    { key: "resume_status", header: "Resume", render: (r) => (
      <span className="inline-flex items-center gap-1.5">
        <Chip tone={RESUME[r.resume_status].tone} title={r.resume_error || undefined}>{RESUME[r.resume_status].label}</Chip>
        {r.resume_status !== "missing" && r.resume_status !== "skipped" && (
          <button className="link text-xs" onClick={() => download(outreach.resumePath(o.id, r.student_id), `${r.roll_no ?? "resume"}.pdf`)}>View</button>
        )}
      </span>
    ) },
  ];
  const invited: Column<OutreachRow>[] = [
    { key: "email_status", header: "Email", render: (r) => r.email_status === "sent" ? <Chip tone="green">Sent</Chip> : r.email_status === "failed" ? <Chip tone="red" title={r.email_error}>Failed</Chip> : <span className="muted">Not sent</span> },
    { key: "reminders_sent", header: "Reminders", align: "right" },
    { key: "response", header: "Response", render: (r) => r.response === "applied" ? <Chip tone="green">Applied</Chip> : r.response === "declined" ? <Chip tone="slate">Declined</Chip> : <span className="muted">Awaiting</span> },
  ];
  const includeCol: Column<OutreachRow> = {
    key: "included", header: "Invite", sortValue: (r) => (r.included ? 1 : 0), render: (r) =>
      o.status === "matched" && r.academic_status === "eligible" && r.resume_status === "processed" ? (
        <input type="checkbox" aria-label={`Invite ${r.name}`} checked={r.included} disabled={include.isPending}
          onChange={(e) => include.mutate({ id: r.student_id, on: e.target.checked })} />
      ) : r.included ? <Chip tone="blue">On list</Chip> : <span className="muted">–</span>,
  };
  const academicView = view === "eligible" || view === "ineligible" || view === "needs_verification";
  const cols = academicView ? academic : view === "invited" ? [...match.slice(0, 4), ...invited] : [...match, includeCol];

  return (
    <section className="card overflow-hidden" aria-labelledby="tbl-h">
      <div className="flex flex-wrap items-center gap-2 border-b border-slate-200 p-3 dark:border-slate-800">
        <h2 id="tbl-h" className="sr-only">Students</h2>
        {views.map(([v, label, n]) => (
          <button key={v} onClick={() => setView(v)} aria-pressed={view === v}
            className={`h-8 rounded-full border px-3 text-sm transition-colors ${view === v ? "border-brand-500 bg-brand-50 text-brand-700 dark:bg-brand-500/15 dark:text-brand-200" : "border-slate-200 hover:border-slate-400 dark:border-slate-700"}`}>
            {label}{n != null ? <span className="ml-1 tabular-nums muted">{n}</span> : null}
          </button>
        ))}
      </div>
      {rows.isLoading && <div className="p-5"><Spinner /></div>}
      {rows.error && <div className="p-5"><ErrorNote error={rows.error} /></div>}
      {include.error && <div className="p-3"><ErrorNote error={include.error} /></div>}
      {rows.data && <DataTable caption="Students in this run" rows={rows.data} columns={cols} rowKey={(r) => r.student_id} empty="No students in this view." />}
    </section>
  );
}

function ReviewPanel({ o, onChange }: { o: OutreachSummary; onChange: (x: OutreachSummary) => void }) {
  const [hi, setHi] = useState(Math.round(o.high_cutoff * 100));
  const [mid, setMid] = useState(Math.round(o.medium_cutoff * 100));
  const [bands, setBands] = useState(o.include_bands);
  const [showMail, setShowMail] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const preview = useQuery({ queryKey: ["tpo", "outreach-preview", o.id, o.stats.included], queryFn: () => outreach.preview(o.id), enabled: showMail });
  const [subject, setSubject] = useState<string | null>(null);
  const [body, setBody] = useState<string | null>(null);
  const saveRules = useMutation({ mutationFn: () => outreach.settings(o.id, { high_cutoff: hi / 100, medium_cutoff: mid / 100, include_bands: bands }), onSuccess: onChange });
  const saveMail = useMutation({
    mutationFn: () => outreach.settings(o.id, { email_subject: subject ?? undefined, email_body: body ?? undefined }),
    onSuccess: (x) => { onChange(x); preview.refetch(); },
  });
  const approve = useMutation({ mutationFn: () => outreach.approve(o.id), onSuccess: onChange });
  const cancel = useMutation({ mutationFn: () => outreach.cancel(o.id), onSuccess: onChange });
  const toggle = (b: "high" | "medium" | "low") => setBands((x) => (x.includes(b) ? x.filter((y) => y !== b) : [...x, b]));

  return (
    <section className="card space-y-5 p-5" aria-labelledby="rv-h">
      <div>
        <h2 id="rv-h" className="section-title">Review and approve</h2>
        <p className="mt-1 text-sm muted">Nothing is sent until you approve the list and then choose to send. Untick students in the table to leave them out.</p>
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <fieldset className="space-y-3">
          <legend className="text-sm font-semibold">Who goes on the list</legend>
          <div className="flex flex-wrap gap-3 text-sm">
            {(["high", "medium", "low"] as const).map((b) => (
              <label key={b} className="flex items-center gap-1.5"><input type="checkbox" checked={bands.includes(b)} onChange={() => toggle(b)} />{BAND_LIST_LABEL[b]}</label>
            ))}
          </div>
          <div className="grid grid-cols-2 gap-3">
            <label className="text-sm"><span className="label">Highly suitable from (%)</span><input type="number" min={0} max={100} className="input" value={hi} onChange={(e) => setHi(Number(e.target.value))} /></label>
            <label className="text-sm"><span className="label">Moderately suitable from (%)</span><input type="number" min={0} max={100} className="input" value={mid} onChange={(e) => setMid(Number(e.target.value))} /></label>
          </div>
          <button className="btn-secondary" onClick={() => saveRules.mutate()} disabled={saveRules.isPending}>Update list</button>
          {saveRules.error && <ErrorNote error={saveRules.error} />}
        </fieldset>
        <div className="space-y-2">
          <p className="text-sm font-semibold">Invitation email</p>
          <button className="btn-secondary" onClick={() => setShowMail((x) => !x)}><Mail className="h-4 w-4" aria-hidden /> {showMail ? "Hide email" : "Preview and edit email"}</button>
        </div>
      </div>

      {showMail && (
        <div className="space-y-3 rounded-lg border border-slate-200 p-4 dark:border-slate-800">
          {preview.isLoading && <Spinner />}
          {preview.data && (
            <>
              <label className="block text-sm"><span className="label">Subject</span>
                <input className="input" value={subject ?? preview.data.subject_template} onChange={(e) => setSubject(e.target.value)} /></label>
              <label className="block text-sm"><span className="label">Message</span>
                <textarea className="input min-h-64 font-mono text-xs" value={body ?? preview.data.body_template} onChange={(e) => setBody(e.target.value)} /></label>
              <p className="text-xs muted">Placeholders: {preview.data.placeholders.map((p) => `{${p}}`).join(" ")}</p>
              <button className="btn-secondary" onClick={() => saveMail.mutate()} disabled={saveMail.isPending || (subject === null && body === null)}>Save email</button>
              {saveMail.error && <ErrorNote error={saveMail.error} />}
              {preview.data.samples[0] && (
                <div>
                  <p className="text-sm font-semibold">How it looks for {preview.data.samples[0].name}</p>
                  <div className="mt-1 rounded-lg bg-slate-50 p-3 text-sm dark:bg-slate-950">
                    <p className="text-xs muted">To: {preview.data.samples[0].to}</p>
                    <p className="mt-1 font-medium">{preview.data.samples[0].subject}</p>
                    <p className="mt-2 whitespace-pre-line">{preview.data.samples[0].body}</p>
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-3 border-t border-slate-200 pt-4 dark:border-slate-800">
        {!confirm ? (
          <button className="btn-primary" onClick={() => setConfirm(true)} disabled={!o.stats.included}>
            <Check className="h-4 w-4" aria-hidden /> Approve list of {o.stats.included ?? 0} students
          </button>
        ) : (
          <>
            <span className="text-sm">Approve {o.stats.included} recipients? Emails are not sent yet.</span>
            <button className="btn-primary" onClick={() => approve.mutate()} disabled={approve.isPending}>Yes, approve</button>
            <button className="btn-ghost" onClick={() => setConfirm(false)}>Back</button>
          </>
        )}
        <button className="btn-danger ml-auto" onClick={() => cancel.mutate()} disabled={cancel.isPending}>Cancel run</button>
      </div>
      {(approve.error || cancel.error) && <ErrorNote error={approve.error ?? cancel.error} />}
    </section>
  );
}

function DispatchPanel({ o, onChange }: { o: OutreachSummary; onChange: (x: OutreachSummary) => void }) {
  const [confirm, setConfirm] = useState(false);
  const send = useMutation({ mutationFn: () => outreach.dispatch(o.id), onSuccess: onChange });
  const cancel = useMutation({ mutationFn: () => outreach.cancel(o.id), onSuccess: onChange });
  return (
    <section className="card space-y-3 p-5" aria-labelledby="dp-h">
      <h2 id="dp-h" className="section-title">Send invitations</h2>
      <p className="text-sm">The list of {o.stats.included} students is approved. Each gets one personalised email and a notification in the portal, inviting them to apply.</p>
      {o.drive_status !== "open" && <p className="text-sm text-amber-700 dark:text-amber-400">Open the drive for applications before sending (edit the drive and set Status to Open).</p>}
      {!o.provider_configured && (
        <div className="flex gap-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm dark:border-amber-900 dark:bg-amber-950">
          <CircleAlert className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
          <span>No email provider is set up, so emails can't be sent. Add SMTP_HOST, SMTP_USER, SMTP_PASSWORD and SMTP_FROM to the server's .env file and restart it.</span>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-3">
        {!confirm ? (
          <button className="btn-primary" onClick={() => setConfirm(true)} disabled={!o.provider_configured || o.drive_status !== "open"}>
            <Send className="h-4 w-4" aria-hidden /> Send {o.stats.included} invitations
          </button>
        ) : (
          <>
            <span className="text-sm">Send {o.stats.included} emails now? This can't be undone.</span>
            <button className="btn-primary" onClick={() => send.mutate()} disabled={send.isPending}>{send.isPending ? "Sending" : "Send now"}</button>
            <button className="btn-ghost" onClick={() => setConfirm(false)}>Back</button>
          </>
        )}
        <button className="btn-danger ml-auto" onClick={() => cancel.mutate()} disabled={cancel.isPending}>Cancel run</button>
      </div>
      {(send.error || cancel.error) && <ErrorNote error={send.error ?? cancel.error} />}
    </section>
  );
}

function ResponsesPanel({ o, onChange }: { o: OutreachSummary; onChange: (x: OutreachSummary) => void }) {
  const retry = useMutation({ mutationFn: () => outreach.dispatch(o.id), onSuccess: onChange });
  const remind = useMutation({ mutationFn: () => outreach.remind(o.id) });
  return (
    <section className="card space-y-3 p-5" aria-labelledby="rp-h">
      <h2 id="rp-h" className="section-title">Student responses</h2>
      {o.status === "dispatching" ? <Spinner label="Sending emails" /> : (
        <dl className="grid grid-cols-2 gap-3 sm:grid-cols-5">
          <Tile label="Emails sent" value={o.stats.emails_sent} />
          <Tile label="Email failed" value={o.stats.emails_failed} tone={o.stats.emails_failed ? "text-rose-700 dark:text-rose-400" : ""} />
          <Tile label="Applied" value={o.responses.applied} tone="text-emerald-700 dark:text-emerald-400" />
          <Tile label="Declined" value={o.responses.declined} />
          <Tile label="Awaiting reply" value={o.responses.none} />
        </dl>
      )}
      <div className="flex flex-wrap items-center gap-3">
        {!!o.stats.emails_failed && (
          <button className="btn-secondary" onClick={() => retry.mutate()} disabled={retry.isPending}><RotateCcw className="h-4 w-4" aria-hidden /> Retry failed emails</button>
        )}
        <button className="btn-secondary" onClick={() => remind.mutate()} disabled={remind.isPending || !o.responses.none}><Mail className="h-4 w-4" aria-hidden /> Remind students who haven't replied</button>
        {remind.data && <span className="text-sm muted">{remind.data.sent} reminder{remind.data.sent === 1 ? "" : "s"} sent{remind.data.skipped ? `, ${remind.data.skipped} not due yet` : ""}</span>}
      </div>
      <p className="text-xs muted">
        {o.auto_remind ? "Automatic reminders are on: " : ""}at most 2 reminders per student, 24 hours apart, only before the deadline.
      </p>
      {(retry.error || remind.error) && <ErrorNote error={retry.error ?? remind.error} />}
    </section>
  );
}
