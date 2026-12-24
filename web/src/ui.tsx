import { useCallback, useEffect, useState, type ReactNode } from "react";

export const BRANDS = { homes: "Homes", wealth: "Wealth", finance: "Finance" } as const;
export const INTENTS: Record<string, string> = {
  new_enquiry: "New enquiry", existing_customer: "Existing customer", complaint: "Complaint",
  supplier: "Supplier", spam: "Spam",
};
export const SYSTEMS: Record<string, string> = {
  process: "Reading a webhook", "hubspot.contact": "HubSpot contact", "monday.enquiry": "Monday enquiry",
  "monday.referral": "Monday referral", "monday.deal": "Monday deal", "xero.invoice": "Xero invoice",
  "mail.reply": "Email reply",
};
export const brandName = (b: string | null) => BRANDS[b as keyof typeof BRANDS] ?? "Undecided";

export function when(iso: string) {
  return new Date(iso).toLocaleString("en-AU", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
}

export function useData<T>(load: () => Promise<T>) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const refresh = useCallback(
    () => load().then((d) => { setData(d); setError(""); }, (e: Error) => setError(e.message)), [load]);
  useEffect(() => { void refresh(); }, [refresh]);
  return { data, error, refresh };
}

export function Page({ title, intro, action, children }: {
  title: string; intro?: ReactNode; action?: ReactNode; children: ReactNode;
}) {
  return (
    <section>
      <header className="page-head">
        <div><h1>{title}</h1>{intro && <p>{intro}</p>}</div>
        {action}
      </header>
      {children}
    </section>
  );
}

export function State({ data, error, empty }: { data: unknown[] | object | null; error: string; empty?: string }) {
  if (error) return <p className="note bad" role="alert">Could not load this. {error}</p>;
  if (!data) return <p className="note">Loading…</p>;
  if (Array.isArray(data) && !data.length && empty) return <p className="note">{empty}</p>;
  return null;
}

export const Tag = ({ kind, children }: { kind?: string; children: ReactNode }) =>
  <span className={`tag ${kind ?? ""}`}>{children}</span>;
