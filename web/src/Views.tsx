import { useState } from "react";
import { api } from "./api";
import type { Way } from "./types";
import { brandName, INTENTS, Page, State, SYSTEMS, Tag, useData, when } from "./ui";

export function Enquiries() {
  const { data, error } = useData(api.enquiries);
  const [find, setFind] = useState("");
  const rows = data?.filter((e) => `${e.full_name} ${e.message}`.toLowerCase().includes(find.toLowerCase()));
  return (
    <Page title="Enquiries" intro="What came in, where it went, and why."
      action={<input type="search" placeholder="Search name or message" aria-label="Search name or message" value={find} onChange={(e) => setFind(e.target.value)} />}>
      <State data={rows ?? null} error={error} empty={find ? "No enquiry matches that search." : "No enquiries yet."} />
      <ul className="list">
        {rows?.map((e) => (
          <li key={e.id}>
            <div className="who"><strong>{e.full_name}</strong><span>{e.email ?? e.phone}</span><time>{when(e.created_at)}</time></div>
            <div>
              {e.message && <p>{e.message}</p>}
              <div className="tags">
                <Tag kind={e.brand ? "" : "wait"}>{e.intent === "spam" ? "Not sent on" : brandName(e.brand)}</Tag>
                {e.intent !== "new_enquiry" && <Tag>{INTENTS[e.intent]}</Tag>}
                {e.urgency === "high" && <Tag kind="urgent">Urgent</Tag>}
                {e.on_hold && <Tag kind="wait">Possible duplicate</Tag>}
                {e.triage.removed?.map((r, i) => <Tag key={i} kind="safe">Removed a {r}</Tag>)}
              </div>
              {!!e.triage.facts.length && <p className="why">{e.triage.facts.map((f) => `${f.field}: “${f.quote}”`).join(", ")}</p>}
            </div>
          </li>
        ))}
      </ul>
    </Page>
  );
}

const seconds = (s: number | null) => (s === null ? "–" : s < 1 ? "under 1 s" : `${s} s`);

export function Overview() {
  const { data: d, error } = useData(api.overview);
  if (!d) return <Page title="Overview"><State data={d} error={error} /></Page>;
  const i = d.impact;
  return (
    <Page title="Overview" intro={`The last ${i.days} days.`}>
      <dl className="stats">
        <div><dt>Hours of manual work saved</dt><dd>{i.hours_saved}</dd><small>Estimate, from the table below</small></div>
        <div><dt>Webhook to board, typical</dt><dd>{seconds(i.seconds_to_board.p50)}</dd><small>Measured, when no person was needed</small></div>
        <div><dt>Repeat webhooks ignored</dt><dd>{i.repeat_webhooks_ignored}</dd><small>Each would have been a duplicate</small></div>
        <div><dt>Failures waiting</dt><dd>{d.jobs.dead ?? 0}</dd><small>{d.jobs.dead ? "Need an admin to retry" : "Nothing is stuck"}</small></div>
      </dl>
      <h2>Where the hours come from</h2>
      <div className="scroll"><table>
        <thead><tr><th>Step done for you</th><th className="n">Times</th><th className="n">Minutes by hand</th><th className="n">Total minutes</th></tr></thead>
        <tbody>
          {i.steps.map((s) => <tr key={s.kind}><td>{s.label}</td><td className="n">{s.count}</td><td className="n">{s.minutes_each}</td><td className="n">{s.minutes}</td></tr>)}
          <tr><td>Less the time people spent on decisions</td><td className="n">{i.decisions}</td><td className="n">{i.review_minutes_each}</td><td className="n">{i.decisions ? `−${i.decisions * i.review_minutes_each}` : 0}</td></tr>
        </tbody>
      </table></div>
      <p className="why">“Minutes by hand” is an assumption. Time your own team and change it in impact.py.</p>
      <h2>Enquiries by business</h2>
      <div className="scroll"><table><tbody>
        {d.brands.map((b) => <tr key={b.brand}><td>{brandName(b.brand)}</td><td className="n">{b.n}</td></tr>)}
      </tbody></table></div>
    </Page>
  );
}

const PROBLEMS: Record<string, string> = {
  missing: "Missing there", changed: "Different there", duplicate: "There more than once", stray: "Not one of ours",
};

export function Health({ changed }: { changed: () => void }) {
  const failures = useData(api.failures);
  const checks = useData(api.checks);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function act(f: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await f(); await Promise.all([failures.refresh(), checks.refresh()]); changed(); }
    catch (e) { setError((e as Error).message); }
    setBusy(false);
  }
  const last = checks.data?.[0];
  return (
    <Page title="Health" intro="What failed, and whether the other systems still match our records.">
      {error && <p className="note bad" role="alert">{error}</p>}
      <h2>Gave up and needs a person</h2>
      <State data={failures.data} error={failures.error} empty="Nothing has failed." />
      {!!failures.data?.length && <div className="scroll"><table>
        <thead><tr><th>What</th><th>Record</th><th>Problem</th><th className="n">Tries</th><th /></tr></thead>
        <tbody>{failures.data.map((f) => (
          <tr key={f.id}><td>{SYSTEMS[f.kind] ?? f.kind}</td><td className="id">{f.key}</td><td>{f.last_error}</td><td className="n">{f.attempts}</td>
            <td><button disabled={busy} onClick={() => act(() => api.replay(f.id))}>Try again</button></td></tr>))}</tbody>
      </table></div>}
      <div className="page-head sub">
        <div><h2>Do the other systems match?</h2>
          {last && <p>Last checked {when(last.started_at)}: {last.checked} records, {last.findings.length ? `${last.findings.length} did not match` : "all matched"}.</p>}</div>
        <button disabled={busy} onClick={() => act(api.runCheck)}>Check now</button>
      </div>
      <State data={checks.data} error={checks.error} empty="No check has run yet." />
      {checks.data?.some((c) => c.findings.length) && <div className="scroll"><table>
        <thead><tr><th>Found</th><th>What</th><th>Record</th><th>Problem</th><th>Action</th></tr></thead>
        <tbody>{checks.data.flatMap((c) => c.findings.map((f, n) => (
          <tr key={`${c.id}-${n}`}><td>{when(c.started_at)}</td><td>{SYSTEMS[f.kind] ?? f.kind}</td><td className="id">{f.key}</td>
            <td>{PROBLEMS[f.problem]}{f.fields.length ? ` (${f.fields.join(", ")})` : ""}</td>
            <td>{f.sent_again ? "Sent again" : "For a person to fix"}</td></tr>)))}</tbody>
      </table></div>}
    </Page>
  );
}

const SERIES = [["lost", "Lost"], ["duplicates", "Duplicated"], ["wrong_status", "Wrong deal status"]] as const;

function Bars({ ways }: { ways: Way[] }) {
  const total = (w: Way) => SERIES.reduce((n, [k]) => n + w[k], 0);
  const max = Math.max(...ways.map(total), 1);
  return (
    <figure className="bars">
      <ul className="legend">{SERIES.map(([k, l]) => <li key={k}><i className={k} />{l}</li>)}</ul>
      {ways.map((w) => (
        <div className="bar-row" key={w.name}>
          <span>{w.name}</span>
          <div className="track">
            {SERIES.filter(([k]) => w[k] > 0).map(([k, l]) => (
              <i key={k} className={k} style={{ width: `${(w[k] / max) * 88}%` }} title={`${l}: ${w[k]}`} />))}
            <b>{total(w)}</b>
          </div>
        </div>
      ))}
    </figure>
  );
}

export function Evidence() {
  const { data: d, error } = useData(api.reports);
  const r = d?.reliability, t = d?.triage;
  return (
    <Page title="Evidence" intro="Test results, not live figures. Both can be re-run from the repository.">
      <State data={d} error={error} />
      {r && <>
        <h2>Problem records after the same {r.webhooks.toLocaleString("en-AU")} webhooks and the same rate of faults</h2>
        <Bars ways={r.ways} />
        <div className="scroll"><table>
          <thead><tr><th>Approach</th>{SERIES.map(([k, l]) => <th className="n" key={k}>{l}</th>)}<th className="n">Left after “Try again”</th></tr></thead>
          <tbody>{r.ways.map((w) => <tr key={w.name}><td>{w.name}</td>{SERIES.map(([k]) => <td className="n" key={k}>{w[k]}</td>)}<td className="n">{w.left_after_retry ?? "–"}</td></tr>)}</tbody>
        </table></div>
        <p className="why">{r.seeds} runs describing {r.records.toLocaleString("en-AU")} enquiries and deals, against simulated HubSpot and Monday, with repeats, late arrivals, rate limits, errors, lost replies and crashes. When Groundwork gives up on a record it lists it on the Health page, and the last column is what remained after retrying those. The single flows keep no such list.</p>
      </>}
      {t && <>
        <h2>Reading {t.ways[0]?.customers} customer messages it had never seen</h2>
        <div className="scroll"><table>
          <thead><tr><th>Reader</th><th className="n">Right business</th><th className="n">Asked a person</th><th className="n">Wrong business</th><th className="n">Complaints caught</th><th className="n">Urgent caught</th></tr></thead>
          <tbody>{t.ways.map((w) => <tr key={w.name}><td>{w.name}</td><td className="n">{w.right_business}</td><td className="n">{w.to_a_person}</td><td className="n">{w.wrong_business}</td>
            <td className="n">{w.complaints_caught} of {w.complaints}</td><td className="n">{w.name === "Model alone" ? "–" : `${w.urgent_caught} of ${w.urgent}`}</td></tr>)}</tbody>
        </table></div>
        <p className="why">Made-up messages, read by {t.model} on a laptop with no graphics card, about {Math.round(t.median_seconds)} seconds each.</p>
      </>}
    </Page>
  );
}
