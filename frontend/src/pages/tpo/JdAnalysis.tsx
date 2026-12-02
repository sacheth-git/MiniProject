import { Check, CircleAlert } from "lucide-react";
import type { JdAnalysis } from "../../lib/tpo";
import { Chip } from "../../components/ui";

/** What the JD analysis found. Criteria the JD doesn't state are shown as "Not mentioned", never guessed. */
export function JdAnalysisPanel({ a, onUse }: { a: JdAnalysis; onUse: () => void }) {
  const ac = a.academic;
  const academic: [string, string | null][] = [
    ["Minimum CGPA", ac.min_cgpa != null ? String(ac.min_cgpa) : null],
    ["Accepted branches", ac.branches?.length ? ac.branches.join(", ") : null],
    ["Graduation year", ac.graduation_years?.length ? ac.graduation_years.join(", ") : null],
    ["Maximum active backlogs", ac.max_active_backlogs != null ? String(ac.max_active_backlogs) : null],
    ["Backlog history allowed", ac.max_history_backlogs != null ? String(ac.max_history_backlogs) : null],
    ["10th %", ac.min_tenth != null ? `${ac.min_tenth}%` : null],
    ["12th / diploma %", ac.min_twelfth != null ? `${ac.min_twelfth}%` : null],
  ];
  const info: [string, string | null][] = [
    ["Company", a.company], ["Job title", a.job_title], ["Location", a.location],
    ["Application deadline", a.deadline ? new Date(a.deadline).toLocaleDateString() : null],
  ];
  return (
    <section className="rounded-xl border border-brand-200 bg-brand-50/40 p-4 dark:border-slate-700 dark:bg-slate-900" aria-labelledby="jda-h">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="jda-h" className="section-title">What the job description says</h2>
          <p className="mt-0.5 text-sm muted">Check these before using them. Anything not stated is left for you to set.</p>
        </div>
        <button type="button" className="btn-primary" onClick={onUse}><Check className="h-4 w-4" aria-hidden /> Use these details</button>
      </div>

      <div className="mt-4 grid gap-4 md:grid-cols-2">
        <div>
          <h3 className="text-sm font-semibold">Company and role</h3>
          <Facts rows={info} />
        </div>
        <div>
          <h3 className="text-sm font-semibold">Academic eligibility</h3>
          <Facts rows={academic} />
        </div>
      </div>

      {(ac.other_conditions.length > 0 || a.notes.length > 0) && (
        <div className="mt-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm dark:border-amber-900 dark:bg-amber-950">
          <p className="flex items-center gap-1.5 font-medium"><CircleAlert className="h-4 w-4" aria-hidden /> Check these yourself</p>
          <ul className="mt-1 list-disc space-y-0.5 pl-5">
            {a.notes.map((n) => <li key={n}>{n}</li>)}
            {ac.other_conditions.map((n) => <li key={n}>{n}</li>)}
          </ul>
          {ac.other_conditions.length > 0 && (
            <p className="mt-1 text-xs muted">These conditions aren't checked automatically. Add them as eligibility rules if your student records hold that data.</p>
          )}
        </div>
      )}

      <div className="mt-4">
        <h3 className="text-sm font-semibold">Technical requirements</h3>
        {Object.keys(a.skill_groups).length === 0 && <p className="mt-1 text-sm muted">No technical skills found in the JD.</p>}
        <div className="mt-2 space-y-2">
          {Object.entries(a.skill_groups).map(([group, s]) => (
            <div key={group} className="flex flex-wrap items-center gap-1.5 text-sm">
              <span className="w-44 shrink-0 muted">{group}</span>
              {s.required.map((n) => <Chip key={`r-${n}`} tone="blue">{n}</Chip>)}
              {s.preferred.map((n) => <Chip key={`p-${n}`}>{n} · preferred</Chip>)}
            </div>
          ))}
        </div>
        <p className="mt-2 text-xs muted">These skills are used to match students' resumes for this drive.</p>
      </div>
    </section>
  );
}

function Facts({ rows }: { rows: [string, string | null][] }) {
  return (
    <dl className="mt-1 divide-y divide-slate-200 text-sm dark:divide-slate-800">
      {rows.map(([k, v]) => (
        <div key={k} className="flex justify-between gap-3 py-1.5">
          <dt className="muted">{k}</dt>
          <dd className={v ? "text-right font-medium" : "text-right muted"}>{v ?? "Not mentioned in the JD"}</dd>
        </div>
      ))}
    </dl>
  );
}
