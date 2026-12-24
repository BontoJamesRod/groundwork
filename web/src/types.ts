export type Brand = "homes" | "wealth" | "finance";
export type Me = { name: string; role: string; simulated: boolean };

export type Overview = {
  jobs: Record<string, number>;
  brands: { brand: string; n: number }[];
  last_check: { id: number; started_at: string; checked: number; found: number } | null;
  waiting_for_you: number;
  impact: {
    days: number;
    steps: { kind: string; label: string; minutes_each: number; count: number; minutes: number }[];
    review_minutes_each: number;
    decisions: number;
    hours_saved: number;
    repeat_webhooks_ignored: number;
    seconds_to_board: { p50: number | null; p95: number | null };
  };
};

export type Enquiry = {
  id: string; brand: Brand | null; intent: string; urgency: string; message: string; created_at: string;
  consent_share: boolean; full_name: string; email: string | null; phone: string | null; on_hold: boolean;
  triage: { why: string[]; facts: { field: string; quote: string }[]; removed?: string[]; matched?: string };
};

type Person = { full_name: string; email: string | null; phone: string | null; state: string | null };
export type Approval = {
  id: string; brand: Brand | null; created_at: string;
  kind: "merge_contacts" | "send_reply" | "share_with_brand" | "create_invoice" | "check_triage";
  subject: { reply?: string; to?: string; reason?: string; suggested?: Brand | null; why?: string[];
             deal_ref?: string; fee_cents?: number };
  enquiry?: { message: string; brand: Brand | null; intent: string; urgency: string; full_name: string;
              email: string | null };
  people?: Person[];
};

export type Failure = { id: number; kind: string; key: string; attempts: number; last_error: string;
                        finished_at: string };
export type Check = { id: number; started_at: string; checked: number;
  findings: { kind: string; key: string; problem: string; fields: string[]; sent_again: boolean }[] };

export type Way = { name: string; lost: number; duplicates: number; wrong_status: number;
                    dead_jobs?: number; left_after_retry?: number };
export type TriageWay = {
  name: string; customers: number; right_business: number; wrong_business: number; to_a_person: number;
  complaints: number; complaints_caught: number; urgent: number; urgent_caught: number;
  genuine: number; genuine_binned_as_spam: number;
};
export type Reports = {
  reliability: { seeds: number; webhooks: number; records: number; ways: Way[] } | null;
  triage: { model: string; ways: TriageWay[]; median_seconds: number } | null;
};
