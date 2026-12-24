# Groundwork

**Automation for a property and finance group that doesn't lose enquiries, doesn't create duplicates, and asks a person before anything that matters.**

An enquiry comes in from the website. Groundwork works out which business it is for (Homes, Wealth or
Finance), checks whether the person is already a customer, updates HubSpot and Monday, and drafts a reply. A
person approves replies, referrals, merges and invoices on one page.

**[Try the live demo](https://bontojamesrod.github.io/groundwork/)**: a recording with made-up customers, nothing to install.

![The Decisions page: each card shows a customer's message and what will happen if you approve](docs/decisions.png)

Built with Python, FastAPI, Postgres, n8n, React and TypeScript, and a language model that can run locally.
The group and its customers are made up.

## Why

Connecting a form to a CRM takes an afternoon. The trouble starts later: a webhook arrives twice, HubSpot
times out *after* saving, a server restarts half way. Nothing reports an error, and weeks later someone finds
two copies of one customer and none of another.

So I measured it. The same 6,144 webhooks went through three versions, with the same rates of repeats, late
arrivals, rate limits, server errors, lost replies and crashes:

| | Lost | Duplicated | Wrong deal status |
|---|---|---|---|
| One flow, no retries | 1,557 | 175 | 196 |
| One flow, 3 tries per step | 121 | 607 | 123 |
| **Groundwork** | **1** | **0** | **0** |

Adding retries fixes most losses and **creates more duplicates**, because a timeout doesn't tell you whether
the request worked. The one record Groundwork lost had failed eight times in a row. It was on the Health page,
and pressing "Try again" recovered it.

This ran against simulated HubSpot and Monday, 30 runs and 4,684 records. A test removes one safeguard and
confirms the experiment then reports duplicates. Run it yourself: `groundwork chaos`.

## Does the AI part work?

Partly, and the design allows for that. A small local model (3B parameters, no graphics card) and a set of
keyword rules each read every enquiry. If they agree on the business, it goes through. If not, a person picks.

On 51 customer messages kept aside until the end:

| | Right business | Asked a person | Wrong business |
|---|---|---|---|
| Rules alone | 23 | 25 | 3 |
| Model alone | 38 | 0 | 13 |
| **Both must agree** | 16 | 34 | **1** |

- **Wrong routing fell from 13 to 1, but two thirds of enquiries need a click.** In 22 of those 34 the model's
  suggestion, already selected on the page, was right.
- **It did much better on the messages I developed with** (13 of 17 handled, none wrong). That gap is why the
  second set exists.
- **It misses things.** It caught 5 of 7 complaints, and all 4 spam messages reached a person instead of
  being filtered.
- **The model isn't asked about urgency.** In development it called every message urgent, so rules decide that.
- **8 of 62 drafted replies were replaced** with a standard one for breaking a rule, such as mentioning a
  percentage or a number the customer never gave.

All messages are invented, so real ones will score differently. The obvious next step is a larger model, which
is a change of setting: `LLM_MODEL=... python evals/run.py evals/test.txt`.

## Try it

Needs Python 3.11+ and Node 20+. No accounts, no Docker, no database to install.

```bash
pip install -e ".[dev]"
cd web && npm ci && npm run build && cd ..
groundwork demo
```

Open http://127.0.0.1:8000 and sign in with `demo-admin`. Then sign in as `demo-homes` or `demo-accounts` to
see how little each role is shown.

`docker compose up --build` starts it with Postgres and n8n instead. I haven't been able to test that file yet.

## What's inside

| | |
|---|---|
| **n8n** | Three workflows: website form, weekday morning check, error alerts. [Details](n8n/README.md) |
| **Integrations** | HubSpot, Monday (GraphQL), Xero, email. Each can check whether its last attempt worked before trying again |
| **Data** | One Postgres database as the source of truth, a job queue in the same transaction, matching that handles nicknames, phone formats and couples who share an email |
| **Checks** | Reconciliation compares every outside record with ours, resends what is missing or changed, and reports duplicates |
| **Guardrails** | Contact details hidden from the model, extracted facts must quote the message, unsafe drafts replaced, a person approves anything that leaves |
| **Privacy** | Tax file and card numbers removed before saving, sharing between businesses only with consent, access by role, an audit log that can't be edited |
| **Reporting** | Hours saved, with every assumption shown on the page, and measured time from webhook to board |

More: [how it works and why](docs/architecture.md) · [runbook](docs/runbook.md) · [privacy](docs/privacy.md)

## What is and isn't proven

**Tested:** 84 automated tests on real Postgres, including a crash at each risky moment and four workers at
once. The n8n workflows were run on n8n 1.123 against a live copy.

**Not tested:** real HubSpot, Monday, Xero or email accounts. The connectors follow those APIs, but the first
live run will need the [setup steps](docs/runbook.md#go-live) and probably some fixes. The other [known limits](docs/architecture.md#known-limits) are written down too.

```bash
pytest                                  # tests
groundwork chaos                        # the reliability experiment, about a minute
python evals/run.py evals/test.txt      # AI scores, from saved answers
```
