import type { Approval, Check, Enquiry, Failure, Me, Overview, Reports } from "./types";

export const DEMO = import.meta.env.MODE === "demo";

export class SignedOut extends Error {}

let token = sessionStorage.getItem("token") ?? "";

export function signIn(t: string) {
  token = t;
  if (t) sessionStorage.setItem("token", t);
  else sessionStorage.removeItem("token");
}

async function call<T>(path: string, body?: unknown): Promise<T> {
  if (DEMO) return (await import("./demo")).answer(path, body) as Promise<T>;
  const r = await fetch(`/api/${path}`, {
    method: body === undefined ? "GET" : "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (r.status === 401) throw new SignedOut("That access code was not recognised.");
  if (!r.ok) {
    const detail = await r.json().then((d) => d.detail, () => null);
    throw new Error(typeof detail === "string" ? detail : `The server answered ${r.status}.`);
  }
  return r.json();
}

export const api = {
  me: () => call<Me>("me"),
  overview: () => call<Overview>("overview"),
  enquiries: () => call<Enquiry[]>("enquiries"),
  approvals: () => call<Approval[]>("approvals"),
  decide: (id: string, d: { approve: boolean; reply?: string; brand?: string }) =>
    call<{ status: string }>(`approvals/${id}`, d),
  failures: () => call<Failure[]>("failures"),
  replay: (id: number) => call<{ status: string }>(`failures/${id}/replay`, {}),
  checks: () => call<Check[]>("checks"),
  runCheck: () => call<Check>("checks", {}),
  reports: () => call<Reports>("reports"),
};
