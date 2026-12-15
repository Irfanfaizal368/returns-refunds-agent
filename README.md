# Relay · Returns & refunds agent

[Try the live demo](https://returns-refunds-agent.onrender.com/) · [Explore the API](https://returns-refunds-agent.onrender.com/docs) · [Walk through a lost payment response](#try-it)

What if a refund succeeds but confirmation arrives late or twice? Relay uses AI or local rules to interpret the request, checks eligibility in Python and requires human approval. It then tracks the payment provider's refund ID so a repeated notification can't pay the customer twice.

**FastAPI · SQLite · Groq structured outputs · Python 3.10+**

All orders are fictional. A visitor plays both customer and reviewer. The public demo uses local simulation. [Stripe test mode](#delayed-stripe-test-refund) is optional for private runs. Render Free may take a minute to wake up after inactivity, and demo cases can reset.

**[Watch: one Stripe sandbox refund, two notifications (44 seconds)](docs/a110-stripe-test.mp4)** · [Architecture](#architecture) · [Evaluation and failures](eval/README.md) · [Run locally](#run-locally)

### What happens when a payment response goes missing?

| Case | What to try | Expected evidence |
| --- | --- | --- |
| A108 · lost response | Retry the same simulated refund. | One stored receipt, then a reconciliation event. |
| A110 · delayed event | Replay the same confirmation. | No second receipt; the duplicate count increases. |
| A109 · partial refund | Ask for $50.01 when only $50 remains. | Policy blocks the excess before payment. |

<details>
<summary>API recording and offline walkthrough</summary>

[Offline walkthrough](docs/a110-offline.mp4) · [38-second API trace](docs/relay.mp4) · [Recorded HTTP results](docs/demo.jsonl)

![Recorded API responses: a late request, a blocked attempt before approval, then a lost response and reconciliation](docs/relay.gif)

</details>

## Try it

1. Choose **A108 · Lost payment response**. Use local rules or opt in to Groq classification. Click **Check request**.
2. Review the amount and delivery date. Enter a fictional alias and approve. Approval alone doesn't create a receipt.
3. Click **Simulate $159.00 refund**, then **Reconcile receipt**. Check the activity history for one submission.
4. Try **A102** (day 31), **A107** (decline), or **A109** ($65 paid, $15 previously refunded). Ask for `Refund $50.01 for A109` to see the balance check.

### Delayed Stripe test refund

**A110** separates *submitting* a refund from *confirming* it. Select the damaged adapter, check the request, approve as a fictional reviewer and submit the $24 test refund. The first response gives a refund ID, **not a receipt**.

**Connected sandbox result:** In one browser run with local classification, Stripe initially reported `pending`. Relay observed the `charge.refund.updated` confirmation 2 min 30 s after submission. After one replay, listing Stripe refunds for that PaymentIntent returned **one successful $24 test refund**. SQLite held one matching receipt and counted one ignored duplicate. The recording skips idle waiting; the elapsed time is one observation, not a latency benchmark.

| Mode | How to confirm | What runs |
|---|---|---|
| Stripe simulation · Offline (default) | Click **Deliver delayed confirmation** | A local fixture delivers a synthetic `refund.updated` event. No Stripe calls. |
| Stripe · Test mode (private only) | Click **Check Stripe for confirmation**; check again if pending | Relay creates a test PaymentIntent with [Stripe's asynchronous refund test method](https://docs.stripe.com/testing#refunds), requests the approved amount, then pulls a matching [Stripe Event](https://docs.stripe.com/api/events/list). |

Now click **Replay same notification**. The event ID and receipt stay the same; only the duplicate counter increases. This is a pull-based demo, not a webhook endpoint. The server retrieves the original event by ID in test mode; the browser never supplies a payment ID, amount or event.

For private Stripe testing, use an isolated sandbox with permission to create PaymentIntents and refunds and read Events. Inject `RELAY_STRIPE_TEST_KEY` through a secret manager before starting the local server below. Use a dedicated `RETURNS_DB` per sandbox and keep the account fixed. Only test keys are accepted. **Do not configure this key on the public demo:** visitors can play both roles. The mode is saved at intake; switching modes requires a new workspace. A test API failure never silently switches to the fixture.

**Recovery:** Stripe requests use separate, stable [idempotency keys](https://docs.stripe.com/api/idempotent_requests) for the test payment and refund. Retry the same case on a lost response. If the payment ID was saved but the refund response was lost, Relay checks Stripe for an existing refund on that payment before resubmitting. It refuses ambiguous matches. Relay stops resubmitting after 23 hours, before Stripe may prune keys. Once a refund ID is saved, further processing requests cannot send another refund. On confirmation, Relay matches test mode, payment, refund, USD amount and case metadata before committing the event ID, case result and receipt together. Failed or canceled refunds get no receipt.

**Scope:** The demo handles the first terminal event, not later reversals. Stripe retains events for 30 days; each check scans up to 500 recent refund events. Use a quiet sandbox and inspect Stripe manually if a case exceeds those limits. The automated Stripe tests use mocked HTTP responses, not a connected account. In the concurrency test, **16 simultaneous event deliveries → 1 confirmation, 15 duplicates ignored**.

## What was measured?

| First run on 24 new synthetic messages | Exact routing | Unexpected cases | Median / p95 |
|---|---:|---:|---:|
| Local rules | 20/24 | 1 | 0.019 / 0.452 ms |
| Groq GPT-OSS 20B + policy | 22/24 | 1 | 251 / 364 ms |

Groq recognized indirect requests but sent a replacement request to review. After adding guards for exchanges and status questions, **23/24** AI-assisted routes matched on the same set, with **zero unexpected cases**. That's a regression result, not a new holdout. No benchmark message authorized a payment. [See the mistakes, cost estimate and raw runs](eval/README.md).

**Reliability:** the concurrency test sends 16 intake requests for one order, races 8 reviews, then makes 16 processing calls. It asserts one case, one successful review, one receipt and four audit events. Tests also cover rejection, payment changes, declines, replays and database reopening.

## Architecture

```mermaid
flowchart TD
  Client[Browser or API client] --> API[FastAPI]
  API --> Intake[Request classifier]
  Intake -->|Opt in| Groq[Groq JSON schema]
  Intake -->|Default or failure| Rules[Local rules]
  Rules --> Policy[Order lookup and policy]
  Groq -->|Intent and reason only| Policy
  Policy -->|Eligible| Pending[(SQLite pending case)]
  Policy -->|Ineligible or unclear| Explain[Policy explanation]
  Pending --> Review{Human review}
  Review -->|Reject| Closed[Closed]
  Review -->|Approve| Ready[Approved]
  Ready -->|Explicit process call| Pay[Recheck order and balance]
  Pay --> Sandbox[Local payment simulator]
  Pay -->|A110| Stripe[Stripe test API or offline fixture]
  Stripe --> Await[Await matching refund event]
  Await -->|Success only| Receipt[(One receipt per case)]
  Sandbox -->|Successful simulation| Receipt
  Receipt -->|Acknowledge or reconcile| Done[Case marked refunded]
```

- **Language is advisory.** The model returns two enums, not tool calls. Python extracts order IDs and explicit USD amounts, evaluates days 0–30 inclusive and generates explanations. Invalid output, timeouts and rate limits fall back to rules. Natural language can still be misunderstood; inspect the proposed amount before approving.
- **Clarification is intentional.** Use a short, unconditional request like `Refund $20 for A101`. The rules may ask again for a message with `if` or an adjustment word like `less`, even when it describes something unrelated. Bare fractions such as `received 1/2` are ambiguous; use `received on 1/2` for a date. A clarification creates no case.
- **Decisions are final.** A unique `(workspace, order_id)` prevents competing cases. Partial refunds use integer cents, capped at paid minus prior refunds. This sandbox permits only one case even after a rejection or partial refund.
- **Two commits model a lost acknowledgment.** SQLite WAL plus `BEGIN IMMEDIATE` serializes writes. The simulator stores a receipt keyed by case ID before acknowledging it. A108 deliberately skips acknowledgment; a retry finds the receipt and records `reconciled`. A107 declines without a receipt. This is not a guarantee about an external processor.

## Run locally

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -v
uvicorn api:create_app --factory --port 8321 --no-access-log
```

Open [the desk](http://127.0.0.1:8321) or [interactive OpenAPI docs](http://127.0.0.1:8321/docs). To use [Groq structured outputs](https://console.groq.com/docs/structured-outputs), set `GROQ_API_KEY` in the server environment before starting. Local rules require no credentials. `RETURNS_DB` defaults to `returns.db`; reuse the file to retain cases between restarts.

From another terminal with the virtual environment active, run `python demo.py` or `python demo.py --ai` to replay the API workflow in a fresh workspace. The animation condenses the recorded JSON responses and uses a **scripted** reviewer action.

### HTTP integration

Use a random 32-byte lowercase hex `X-Workspace` header on every `/api` request. Keep it private. The server stores its hash; the browser retains the key in local storage when available.

```bash
desk=http://127.0.0.1:8321
workspace=$(python -c 'import secrets; print(secrets.token_hex(32))')
curl -s "$desk/api/intake" -H "X-Workspace: $workspace" \
  -H 'Content-Type: application/json' \
  -d '{"message":"Please refund me $12.50 for A109","use_ai":false}'
```

| Route | Contract |
|---|---|
| `GET /health` | Storage readiness, configured AI and payment mode |
| `POST /api/intake` | Message (3–500 characters), optional `use_ai`; returns status, explanation, amount in cents and case ID when applicable |
| `GET /api/cases` | This workspace's cases, newest first, with reviewer, events and acknowledged receipt |
| `POST /api/cases/{id}/review` | `{"decision":"approve","reviewer":"Sam"}` or `reject` |
| `POST /api/cases/{id}/process` | Send `{}`. Returns `refunded`, `declined`, `timeout` or `awaiting_confirmation`; retry the same case on timeout |
| `POST /api/cases/{id}/notification` | A110 only. Send `{}` to check for a final event or replay it. Returns `awaiting_confirmation`, `refunded`, `declined` or `duplicate_ignored`. An unverified provider result returns HTTP 502. |

Business outcomes use HTTP 200. Missing case: 404. Invalid transition: 409. Missing or oversized POST length: 413. Invalid input: 422. Write limit: 429. Storage error: 503. Refresh case history before retrying.

### Deployment boundaries

Run one worker: `uvicorn api:create_app --factory --host 0.0.0.0 --port "$PORT" --no-access-log`. Set `/health` as the health check. Data on an ephemeral filesystem can disappear on restart or deploy. Limits are shared **per process**: 100 POSTs/minute and up to 6 Groq calls/minute or 100/day, reset by restart. These are not billing controls.

Use fictional data only. With AI enabled, the message goes to Groq; the ledger retains the reason and reviewer alias, not the message. **New workspace** rotates the local key; it does not delete records. A workspace key grants both roles, not verified employee identity. Before real use: authenticated roles and order ownership, durable shared storage, retention controls, distributed rate limits, and a provider with idempotency keys and verified reconciliation.
