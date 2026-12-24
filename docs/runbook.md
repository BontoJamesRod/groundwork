# Runbook

For whoever looks after this next.

## Go live

1. Create the custom fields: a HubSpot contact property `groundwork_id` with *unique value* on, and
   on each Monday board text columns with the ids `groundwork_id`, `intent`, `urgency`, `facts`
   (deals board: `groundwork_id`, `brand`, `milestone`).
2. Fill in `.env` from `.env.example`, load it into the environment, and run `groundwork migrate`.
3. Run `groundwork serve`. It refuses to start with missing or weak settings and says which.
4. Import the workflows in `n8n/workflows` and set the four variables in [n8n/README.md](../n8n/README.md).
5. Send one test enquiry, then press **Check now** on the Health page.

## When something is wrong

| You see | It means | Do this |
|---|---|---|
| `HTTP 401` or `403` on the Health page | A token expired or lost access | Replace the token, restart, press **Try again** |
| `HTTP 400` or `contact rejected` | That system refuses the data | Fix the record or field there, then **Try again** |
| `no contact with this email yet` | A deal arrived but its enquiry never did | Check the form is sending, then **Try again** |
| `/healthz` answers 503 | Work is ready but nothing is doing it | Check the worker is running and can reach the database |
| "There more than once" | A duplicate in the other system | Keep the one with activity, delete the other |
| "Not one of ours" | A record we don't recognise, or one left after a merge | Merge or delete it there |
| Every enquiry asks a person | The model is unreachable or answering badly | Check `LLM_BASE_URL`. Enquiries still flow meanwhile |

## Routine

- `groundwork purge --days 90` on a schedule deletes the raw contents of old webhooks.
- Back up Postgres. It is the only copy of approvals and the audit log.
- After changing the prompt, model or word lists, run `python evals/run.py evals/dev.txt`.
