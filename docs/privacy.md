# Personal information

How the design relates to the Australian Privacy Principles (APPs). This is an engineering note, not
legal advice. A real deployment needs its own review.

| Principle | What the system does |
|---|---|
| Collect only what is needed (APP 3) | Unknown webhook fields are dropped. Tax file, Medicare, card and bank account numbers typed into a message are removed before saving |
| Use it only for why it was given (APP 6) | An enquiry to one business goes to another only if the customer ticked the box **and** a person approves. Without the tick, the idea is never raised |
| Overseas disclosure (APP 8) | The model can run locally. If a hosted one is used, names, emails, phones and street addresses are replaced with placeholders first |
| Keep it accurate (APP 10) | Uncertain matches wait for a person. Reconciliation finds copies that have drifted |
| Keep it safe, delete when done (APP 11) | Signed webhooks, access by role, no customer details in logs, alerts or the audit log. `groundwork purge` deletes raw webhooks |

## Who sees what

| Role | Enquiries | Can decide |
|---|---|---|
| homes, wealth, finance | Their own business | Replies and referrals for their own business |
| accounts | First name and masked contact details, no messages | Invoices |
| admin | Everything | Everything, including merges and unclear enquiries |

## Limits worth knowing

- Placeholders catch the sender's name and common formats. Another person's name inside a message
  ("my wife Priya") still reaches the model.
- Removing tax file numbers relies on a checksum, so about 1 in 11 unrelated 9-digit numbers in a
  message is removed too. That is the safer mistake.
- `purge` clears raw webhooks, not enquiries and contacts. Those need a retention rule from the business.

## What the AI may not do

It sorts, extracts and drafts. It cannot send, merge, invoice or share. Drafts that contain a
guarantee, an approval, a percentage, advice, a link or a number the customer did not give are
replaced with a standard reply before anyone sees them.
