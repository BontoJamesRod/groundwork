import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, DEMO, SignedOut, signIn } from "./api";
import { Decisions } from "./Decisions";
import type { Me } from "./types";
import { Enquiries, Evidence, Health, Overview } from "./Views";

const TABS = [["decisions", "Decisions"], ["enquiries", "Enquiries"], ["overview", "Overview"], ["health", "Health"], ["evidence", "Evidence"]] as const;

function SignIn({ onDone, problem }: { onDone: () => void; problem: string }) {
  const [code, setCode] = useState("");
  function submit(e: FormEvent) { e.preventDefault(); signIn(code.trim()); onDone(); }
  return (
    <main className="sign-in">
      <form onSubmit={submit}>
        <h1>Groundwork</h1>
        <label className="field">Access code
          <input type="password" autoFocus autoComplete="current-password" value={code} onChange={(e) => setCode(e.target.value)} />
        </label>
        {problem && <p className="note bad" role="alert">{problem}</p>}
        <button className="primary" disabled={!code.trim()}>Sign in</button>
      </form>
    </main>
  );
}

export function App() {
  const [me, setMe] = useState<Me | null>(null);
  const [problem, setProblem] = useState("");
  const [checked, setChecked] = useState(false);
  const [waiting, setWaiting] = useState(0);
  const [tab, setTab] = useState(location.hash.slice(1) || "decisions");

  const count = useCallback(() => { api.overview().then((o) => setWaiting(o.waiting_for_you), () => {}); }, []);
  const load = useCallback(() => {
    const tried = !!sessionStorage.getItem("token");
    api.me().then((m) => { setMe(m); setProblem(""); count(); }, (e: Error) => {
      if (e instanceof SignedOut) { signIn(""); if (tried) setProblem(e.message); }
      else setProblem(`Could not reach the server. ${e.message}`);
    }).finally(() => setChecked(true));
  }, [count]);

  useEffect(load, [load]);
  useEffect(() => {
    const f = () => setTab(location.hash.slice(1) || "decisions");
    addEventListener("hashchange", f);
    return () => removeEventListener("hashchange", f);
  }, []);

  if (!checked) return null;
  if (!me) return <SignIn onDone={load} problem={problem} />;
  const tabs = TABS.filter(([k]) => k !== "health" || me.role === "admin");
  return (
    <div className="shell">
      <nav aria-label="Main">
        <strong>Groundwork</strong>
        <ul>{tabs.map(([k, l]) => (
          <li key={k}><a href={`#${k}`} aria-current={tab === k ? "page" : undefined}>{l}{k === "decisions" && waiting > 0 && <span className="count">{waiting}</span>}</a></li>))}</ul>
        <div className="me"><span>{me.name}</span>
          {!DEMO && <button onClick={() => { signIn(""); setMe(null); }}>Sign out</button>}</div>
      </nav>
      <main>
        {me.simulated && <p className="banner">{DEMO
          ? "A recording with made-up customers. Your decisions last until you reload."
          : "Sample mode: made-up customers, and stand-ins for HubSpot, Monday, Xero and email."}</p>}
        {tab === "enquiries" ? <Enquiries /> : tab === "overview" ? <Overview />
          : tab === "health" && me.role === "admin" ? <Health changed={count} /> : tab === "evidence" ? <Evidence />
          : <Decisions changed={count} />}
      </main>
    </div>
  );
}
