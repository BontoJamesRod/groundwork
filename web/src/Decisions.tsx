import { useState } from "react";
import { api } from "./api";
import type { Approval } from "./types";
import { BRANDS, brandName, INTENTS, Page, State, Tag, useData, when } from "./ui";

const TEXT: Record<Approval["kind"], { title: (a: Approval) => string; yes: string; no: string }> = {
  check_triage: { title: () => "Which business is this for?", yes: "Send to this business", no: "Not a real enquiry" },
  merge_contacts: { title: () => "Are these the same person?", yes: "Same person, merge them", no: "Different people" },
  send_reply: { title: (a) => `Send this reply to ${a.enquiry?.full_name}?`, yes: "Send reply", no: "Don't send" },
  share_with_brand: {
    title: (a) => `Pass ${a.enquiry?.full_name} on to ${brandName(a.subject.to ?? null)} as well?`,
    yes: "Pass on", no: "Keep here" },
  create_invoice: { title: (a) => `Draft the referral invoice for ${a.subject.deal_ref}?`, yes: "Create draft in Xero", no: "Don't create" },
};

function Card({ a, done }: { a: Approval; done: () => void }) {
  const [reply, setReply] = useState(a.subject.reply ?? "");
  const [brand, setBrand] = useState<string>(a.subject.suggested ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const t = TEXT[a.kind];

  async function decide(approve: boolean) {
    setBusy(true);
    try {
      await api.decide(a.id, {
        approve,
        ...(a.kind === "send_reply" && approve ? { reply } : {}),
        ...(a.kind === "check_triage" && approve ? { brand } : {}),
      });
      done();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <article className="card">
      <header>
        <h2>{t.title(a)}</h2>
        <div className="tags">
          {a.enquiry?.urgency === "high" && <Tag kind="urgent">Urgent</Tag>}
          {a.enquiry && a.enquiry.intent !== "new_enquiry" && <Tag>{INTENTS[a.enquiry.intent]}</Tag>}
          {a.brand && <Tag>{brandName(a.brand)}</Tag>}
        </div>
      </header>

      {a.enquiry && <blockquote>{a.enquiry.message}<cite>{a.enquiry.full_name}, {when(a.created_at)}</cite></blockquote>}

      {a.kind === "check_triage" && (
        <>
          {!!a.subject.why?.length && <p className="why">Asking because: {a.subject.why.join("; ")}.</p>}
          <fieldset>
            <legend>Business</legend>
            {Object.entries(BRANDS).map(([k, v]) => (
              <label key={k}><input type="radio" name={a.id} checked={brand === k} onChange={() => setBrand(k)} />{v}</label>
            ))}
          </fieldset>
        </>
      )}
      {a.kind === "merge_contacts" && (
        <>
          <p className="why">Asking because: {a.subject.reason}.</p>
          <div className="pair">
            {a.people?.map((p, i) => (
              <dl key={i}><dt>{p.full_name}</dt><dd>{p.email ?? "No email"}</dd><dd>{p.phone ?? "No phone"}</dd></dl>
            ))}
          </div>
        </>
      )}
      {a.kind === "send_reply" && (
        <label className="field">Reply, edit it if you like
          <textarea rows={4} value={reply} onChange={(e) => setReply(e.target.value)} />
        </label>
      )}
      {a.kind === "share_with_brand" && <p className="why">The customer ticked the box agreeing to this.</p>}
      {a.kind === "create_invoice" && (
        <p className="why">
          The deal has settled. Fee: {((a.subject.fee_cents ?? 0) / 100).toLocaleString("en-AU", { style: "currency", currency: "AUD" })}.
          It stays a draft until someone approves it in Xero.
        </p>
      )}

      {error && <p className="note bad" role="alert">{error}</p>}
      <footer>
        <button className="primary" disabled={busy || (a.kind === "check_triage" && !brand)} onClick={() => decide(true)}>{t.yes}</button>
        <button disabled={busy} onClick={() => decide(false)}>{t.no}</button>
      </footer>
    </article>
  );
}

const ORDER: Approval["kind"][] = ["check_triage", "merge_contacts", "create_invoice", "share_with_brand", "send_reply"];

export function Decisions({ changed }: { changed: () => void }) {
  const { data, error, refresh } = useData(api.approvals);
  const rows = data && [...data].sort((a, b) =>
    Number(b.enquiry?.urgency === "high") - Number(a.enquiry?.urgency === "high") || ORDER.indexOf(a.kind) - ORDER.indexOf(b.kind));
  return (
    <Page title="Decisions" intro="Nothing here happens until you say so. Urgent ones come first.">
      <State data={data} error={error} empty="Nothing is waiting for you." />
      <div className="cards">
        {rows?.map((a) => <Card key={a.id} a={a} done={() => { void refresh(); changed(); }} />)}
      </div>
    </Page>
  );
}
