# n8n workflows

Import the three files in `workflows/`. All three were run on n8n 1.123 against a local Groundwork.

| Workflow | What it does |
|---|---|
| 1: website enquiry | Receives the form, maps its fields, signs the request, sends it. The form gets a success only once Groundwork has saved it |
| 2: morning check | Weekdays at 8: compares the outside systems, then posts one message with counts. Silent when there is nothing to say |
| 3: error alert | Posts to chat when either of the others fails. **Leave it inactive.** n8n calls it by itself |

Set these on the n8n server:

| Variable | Value |
|---|---|
| `GROUNDWORK_URL` | Where Groundwork runs |
| `GROUNDWORK_WEBHOOK_SECRET` | Same as `WEBHOOK_SECRET` in Groundwork |
| `GROUNDWORK_TOKEN` | An admin access code |
| `ALERT_WEBHOOK_URL` | A Slack or Teams incoming webhook |
| `N8N_BLOCK_ENV_ACCESS_IN_NODE` | `false`, so the workflows can read the values above |

That last setting lets everyone who can edit workflows read the server's variables. If that includes
people who should not see them, move the values into n8n credentials.

Try the first one:

```bash
curl -X POST http://localhost:5678/webhook/website-enquiry -H "Content-Type: application/json" \
  -d '{"submission_id":"1","full_name":"Zoe Hart","email":"zoe@example.com","message":"We want to refinance our mortgage."}'
```

Send it twice and the second answer says `"duplicate": true`.
