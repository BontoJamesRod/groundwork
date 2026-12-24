-- Every webhook we accept, exactly once per (source, external_id).
create table inbound_events (
  id            bigint generated always as identity primary key,
  source        text not null,
  external_id   text not null,
  type          text not null,
  payload       jsonb not null,           -- tax file numbers, cards etc. already scrubbed
  occurred_at   timestamptz not null,
  received_at   timestamptz not null default now(),
  duplicates    int not null default 0,   -- how many extra deliveries we ignored
  purged_at     timestamptz,
  unique (source, external_id)
);

-- One queue for both processing events and pushing records to other systems.
create table jobs (
  id           bigint generated always as identity primary key,
  kind         text not null,
  key          text not null,
  payload      jsonb not null default '{}',
  status       text not null default 'queued'
               check (status in ('queued','running','done','superseded','dead')),
  attempts     int not null default 0,
  max_attempts int not null default 8,
  run_after    timestamptz not null default now(),
  lease_until  timestamptz,
  lease_token  uuid,
  last_error   text,
  created_at   timestamptz not null default now(),
  finished_at  timestamptz
);
-- At most one waiting job per target. Deliveries read the current record when they
-- run, so one waiting job covers any number of changes made before it starts.
create unique index jobs_one_waiting on jobs (kind, key) where status = 'queued';
create index jobs_ready on jobs (run_after, id) where status in ('queued','running');

create table contacts (
  id           uuid primary key default gen_random_uuid(),
  full_name    text not null,
  email        text,
  email_norm   text,
  phone        text,
  state        text,
  on_hold      boolean not null default false,  -- possible duplicate, waiting for a person
  merged_into  uuid references contacts(id),
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now()
);
create index contacts_email on contacts (email_norm) where merged_into is null;
create index contacts_phone on contacts (phone) where merged_into is null;

create table enquiries (
  id            uuid primary key default gen_random_uuid(),
  event_id      bigint not null unique references inbound_events(id),
  contact_id    uuid not null references contacts(id),
  brand         text check (brand in ('homes','wealth','finance')),  -- null until known
  intent        text not null,
  urgency       text not null,
  message       text not null,
  consent_share boolean not null default false,
  triage        jsonb not null,
  created_at    timestamptz not null default now()
);

create table deals (
  ref           text primary key,
  contact_id    uuid not null references contacts(id),
  brand         text not null check (brand in ('homes','wealth','finance')),
  milestone     text not null,
  milestone_at  timestamptz not null,
  fee_cents     bigint,
  updated_at    timestamptz not null default now()
);

create table approvals (
  id          uuid primary key default gen_random_uuid(),
  kind        text not null check (kind in
              ('merge_contacts','send_reply','share_with_brand','create_invoice','check_triage')),
  key         text not null,              -- stops the same question being asked twice
  brand       text,
  subject     jsonb not null,
  status      text not null default 'pending' check (status in ('pending','approved','rejected')),
  decided_by  text,
  decided_at  timestamptz,
  created_at  timestamptz not null default now(),
  unique (kind, key)
);

-- Which record in which outside system belongs to which of ours.
create table external_refs (
  system       text not null,
  local_id     text not null,
  external_id  text not null,
  content_hash text not null,
  synced_at    timestamptz not null default now(),
  primary key (system, local_id)
);

create table reconcile_runs (
  id          bigint generated always as identity primary key,
  started_at  timestamptz not null default now(),
  checked     int not null,
  findings    jsonb not null
);

create table audit_log (
  id       bigint generated always as identity primary key,
  at       timestamptz not null default now(),
  actor    text not null,
  action   text not null,
  subject  text not null,
  detail   jsonb not null default '{}'
);
create function audit_log_is_append_only() returns trigger language plpgsql as $$
begin
  raise exception 'audit_log is append-only';
end $$;
create trigger audit_log_no_change before update or delete on audit_log
  for each row execute function audit_log_is_append_only();
