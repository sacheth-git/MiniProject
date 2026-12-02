/**
 * Placement outreach in the UI, against the real API:
 * Analyse a JD in the drive editor -> Invite students tab: academic filter -> resume processing -> list -> approve.
 * With no email provider configured on the server, sending must be blocked (never simulated). Then the run is cancelled.
 * Run with the API on :8000:   $env:E2E="1"; npx vitest run src/test/e2e_outreach.test.tsx
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterAll, beforeAll, expect, test, vi } from "vitest";
import { api, E2E, installFetch, renderAs, type Session } from "./e2eHarness";

const run = E2E ? test : test.skip;
const stamp = Date.now();
let tpo: Session;
const students: Session[] = [];

beforeAll(installFetch);
afterAll(async () => {
  for (const s of students) await api("/auth/me", { method: "DELETE" }, s).catch(() => undefined);
  vi.restoreAllMocks();
});

const JD = `Junior Machine Learning Engineer at Outreach Labs
Location: Pune
Eligibility: B.E in CSE or ISE, CGPA >= 7.0, no active backlogs.
Responsibilities
- Build predictive machine learning models in Python
Requirements
- Python, Machine Learning, SQL
Nice to have
- Docker`;

run("JD analysis and the invite-students workflow up to approval; sending is blocked without an email provider", async () => {
  tpo = await api<Session>("/auth/register", { method: "POST", body: JSON.stringify({ email: `tpo-out-${stamp}@e2e.example`, password: "e2e-passw0rd", full_name: "Outreach Officer", role: "tpo", institution_name: `Outreach College ${stamp}` }) });
  const inst = await api<{ invite_code: string }>("/tpo/institution", {}, tpo);
  const pdf = readFileSync(resolve(__dirname, "../../../backend/data/samples/uday_ml.pdf"));
  for (const [i, withResume] of [[1, true], [2, false]] as const) {
    const s = await api<Session>("/auth/register", { method: "POST", body: JSON.stringify({ email: `stu-out-${i}-${stamp}@e2e.example`, password: "e2e-passw0rd", full_name: `Outreach Student ${i}`, role: "job_seeker" }) });
    await api("/auth/join-institution", { method: "POST", body: JSON.stringify({ invite_code: inst.invite_code, consent: true, roll_no: `OUT00${i}` }) }, s);
    if (withResume) {
      const fd = new FormData();
      fd.append("file", new Blob([pdf], { type: "application/pdf" }), "uday.pdf");
      const up = await fetch("http://127.0.0.1:8000/resume/upload", { method: "POST", body: fd, headers: { Authorization: `Bearer ${s.access_token}` } });
      expect(up.status).toBe(201);
    }
    students.push(s);
  }

  // 1. Drive editor: Analyse JD shows what the JD states and fills the form on request.
  let view = renderAs(tpo, "/tpo/drives/new");
  fireEvent.change(await screen.findByLabelText(/Job description/), { target: { value: JD } });
  fireEvent.click(screen.getByRole("button", { name: "Analyse JD" }));
  expect(await screen.findByRole("heading", { name: "What the job description says" }, { timeout: 30_000 })).toBeInTheDocument();
  expect(screen.getAllByText("Not mentioned in the JD").length).toBeGreaterThan(0); // unstated criteria are not guessed
  fireEvent.click(screen.getByRole("button", { name: /Use these details/ }));
  expect(await screen.findByLabelText("Python weight")).toBeInTheDocument(); // moved on to the Skills step
  fireEvent.click(screen.getByRole("button", { name: "Back" }));
  expect((await screen.findByLabelText("Company") as HTMLInputElement).value).toBe("Outreach Labs");
  expect((screen.getByLabelText("Role") as HTMLInputElement).value).toBe("Junior Machine Learning Engineer");
  view.unmount();

  // A drive with no academic rules, so both students are eligible (one has no resume).
  const drive = await api<{ id: string }>("/tpo/drives", { method: "POST", body: JSON.stringify({ company: "Outreach Labs", role: "ML Engineer", jd_text: JD, status: "open", deadline: new Date(Date.now() + 7 * 864e5).toISOString() }) }, tpo);

  // 2. Invite students tab.
  view = renderAs(tpo, `/tpo/drives/${drive.id}`);
  fireEvent.click(await screen.findByRole("tab", { name: "Invite students" }, { timeout: 20_000 }));
  fireEvent.click(await screen.findByRole("button", { name: "Start: check academic eligibility" }));
  fireEvent.click(await screen.findByRole("button", { name: "Process resumes of 2 eligible students" }, { timeout: 20_000 }));
  // Background processing; the tab polls until matching is done.
  await screen.findByRole("heading", { name: "Review and approve" }, { timeout: 90_000 });
  const noResume = await api<{ resume_status: string }[]>(`/tpo/outreach/${(await api<{ id: string }>(`/tpo/drives/${drive.id}/outreach`, {}, tpo)).id}/students?view=missing`, {}, tpo);
  expect(noResume).toHaveLength(1);

  // Put every processed student on the list, then approve.
  fireEvent.click(screen.getByLabelText("Other eligible"));
  fireEvent.click(screen.getByRole("button", { name: "Update list" }));
  const approveBtn = await screen.findByRole("button", { name: "Approve list of 1 students" }, { timeout: 20_000 });
  fireEvent.click(approveBtn);
  fireEvent.click(await screen.findByRole("button", { name: "Yes, approve" }));

  // 3. No email provider on this server: sending is blocked, nothing is simulated.
  expect(await screen.findByText(/No email provider is set up/, {}, { timeout: 20_000 })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Send 1 invitations/ })).toBeDisabled();

  // 4. Cancel the run; nothing was sent.
  fireEvent.click(screen.getByRole("button", { name: "Cancel run" }));
  expect(await screen.findByText(/previous run was cancelled/, {}, { timeout: 20_000 })).toBeInTheDocument();
  await waitFor(async () => {
    const latest = await api<{ status: string; stats: { emails_sent?: number } }>(`/tpo/drives/${drive.id}/outreach`, {}, tpo);
    expect(latest.status).toBe("cancelled");
    expect(latest.stats.emails_sent ?? 0).toBe(0);
  });
  view.unmount();
}, 180_000);
