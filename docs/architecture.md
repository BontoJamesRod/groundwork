# How it works

```mermaid
flowchart LR
  F[Website form] --> N[n8n] -->|signed webhook| I[Intake<br/>check, scrub, save once]
  C[CRM milestones] -->|signed webhook| I
  subgraph PG[Postgres]
    I --> Q[(jobs)]
    R[(contacts, enquiries,<br/>deals, approvals, audit log)]
  end
  Q --> W[Worker]
  W --> T[Triage<br/>rules + model]
  W --> R
  R --> A[Dashboard<br/>a person decides]
  A --> Q
  W --> H[HubSpot]
  W --> M[Monday]
  W --> X[Xero drafts]
  W --> E[Email]
  K[Reconcile] -.compares.- H & M & X
  K --> Q
```

## Who does what

**n8n** handles what changes often and is easy to see on a canvas: which form feeds in, when the
morning check runs, where alerts go. **Python and Postgres** handle what must not go wrong:
saving, matching, retrying, approvals. Three small workflows sit on top of one tested core.

**Postgres is the source of truth.** Outside systems are copies. When they differ, the database
wins, with two exceptions: a Xero invoice someone changed is reported and never overwritten, and
nothing is ever deleted automatically.

## Decisions

**The queue is a Postgres table.** "Save the enquiry" and "remember to tell HubSpot" must both
happen or neither. In one database that is one transaction. With a separate queue it is a problem
to solve. `for update skip locked` handles far more traffic than an enquiry form produces.

**Jobs carry an id, not data.** A delivery reads the current record when it runs. Ten quick changes
become one delivery, and an old retry cannot overwrite newer data.

**A timeout means "don't know".** The request may have worked. Every connector can therefore find
out before trying again: HubSpot by upserting on our own id, Monday by looking the item up, Xero by
invoice number plus an idempotency key, email by an idempotency key.

**Workers hold a lease.** If one dies, its job is picked up when the lease ends. If a slow one wakes
up after that, it can no longer mark the job done, and its changes roll back.

**Retry or stop?** Timeouts, 429s and 5xx are retried with growing, randomised waits, up to 8 times.
A 401 or a rejected record stops at once, because trying again cannot help. Both end up on the
Health page with a "Try again" button.

**Two readers for every enquiry.** The model and the keyword rules must agree on the business.
If not, a person picks. The results are in the [README](../README.md#does-the-ai-part-work).

**Sharing an email is not proof of being the same person.** Couples share them. Contacts link
automatically only if the name fits too. Otherwise the new contact waits, outside the CRM, until
someone answers. Undoing a wrong merge is much harder than answering a question.

## Known limits

- **Monday can still get a duplicate in one case.** If a create request times out and Monday
  finishes it *after* our retry has looked, both are created. Monday has no unique columns to
  prevent that. Reconciliation reports it.
- **Contacts already in HubSpot** need `groundwork_id` filled in before going live. Otherwise a
  matching email is rejected and appears on the Health page.
- **Merging two contacts that are both already in HubSpot** merges them here only. The leftover is
  reported as "not one of ours" for a person to merge there.
- **Xero uses a custom connection,** which covers one organisation and is a paid Xero feature. Several
  organisations would need Xero's sign-in flow with stored refresh tokens.
- **Dashboard access codes** suit a demo. A company should put its own sign-in in front.
- **Urgency and complaints rely on word lists,** in English.
