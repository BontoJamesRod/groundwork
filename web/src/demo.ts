// The public demo has no server. It replays a recording of the sample data and keeps
// decisions in memory until the page is reloaded.
import snapshot from "./snapshot.json";
import type { Approval, Check, Failure, Overview } from "./types";

const s = structuredClone(snapshot) as unknown as {
  approvals: Approval[]; failures: Failure[]; checks: Check[]; overview: Overview;
  [k: string]: unknown;
};

export async function answer(path: string, body?: unknown): Promise<unknown> {
  await new Promise((r) => setTimeout(r, 120));
  if (path.startsWith("approvals/")) {
    s.approvals = s.approvals.filter((a) => `approvals/${a.id}` !== path);
    s.overview.waiting_for_you = s.approvals.length;
    s.overview.impact.decisions += 1;
    return { status: "approved" };
  }
  if (path.startsWith("failures/")) {
    s.failures = s.failures.filter((f) => `failures/${f.id}/replay` !== path);
    s.overview.jobs.dead = s.failures.length;
    return { status: "queued" };
  }
  if (path === "checks" && body) {
    const run = { ...s.checks[0]!, id: s.checks[0]!.id + 1, started_at: new Date().toISOString(), findings: [] };
    s.checks = [run, ...s.checks];
    return run;
  }
  return structuredClone(s[path]);
}
