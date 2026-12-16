# Rasd webhooks: n8n, Zapier, Make or any CRM

Rasd sends signed events to URLs you add under **Settings → Integrations**. Your workflow can also send a client's
status back to Rasd. This guide covers:

1. [Events and payloads](#events)
2. [Verifying the signature](#verify) (Node.js and Python)
3. [Sending a status back](#inbound)
4. [A ready-to-import n8n workflow](#n8n)

Only workspace owners and admins can manage integrations. Each endpoint belongs to one workspace and receives only
that workspace's events.

---

<a id="events"></a>
## 1. Events

| Event | When it is sent |
| --- | --- |
| `lead.qualified` | A client reaches the qualification score. It is sent **once per client**, even if a later search scores the client again. |
| `lead.status_changed` | A client's status changes in the app, through a bulk action, after a message is sent, or through another integration's update. |
| `outreach.sent` | A WhatsApp message or an email is sent to a client from Rasd. |
| `campaign.finished` | A search finishes, fully or partly. |
| `webhook.test` | You pressed **Send test event**. It carries a sample client. |

### Request

```
POST <your URL>
Content-Type: application/json; charset=utf-8
User-Agent: Rasd-Webhooks/1.0
X-Rasd-Event: lead.qualified
X-Rasd-Delivery: 6f1c…            # the same on every retry: use it to drop duplicates
X-Rasd-Timestamp: 1762550000      # unix seconds, set when this attempt was sent
X-Rasd-Signature: sha256=9b2e…    # HMAC-SHA256(secret, timestamp + "." + raw body), hex
```

Every body has the same envelope:

```json
{
  "id": "6f1c…",
  "event": "lead.qualified",
  "created_at": "2026-11-07T20:15:03.120000+00:00",
  "data": { }
}
```

### The client (`lead`) shape

The `lead.qualified`, `lead.status_changed` and `outreach.sent` events all use this shape.

```json
{
  "id": "0b7e…",
  "name": "Bright Smile Dental",
  "website": "https://brightsmile.example",
  "city": "Riyadh",
  "country": "SA",
  "industry": "dental_clinics",
  "contacts": [
    { "type": "email", "value": "hello@brightsmile.example", "verification_status": "verified" },
    { "type": "phone", "value": "+966 11 555 0101", "verification_status": "discovered" },
    { "type": "social", "value": "https://instagram.com/brightsmile", "verification_status": "discovered", "network": "instagram" }
  ],
  "decision_maker": {
    "name": "Sara Ali",
    "role": "Owner",
    "contacts": [{ "type": "email", "value": "sara@brightsmile.example", "verification_status": "verified" }]
  },
  "score": 82,
  "priority": "high",
  "crm_status": "new",
  "follow_up_at": null,
  "url": "https://rasdclients.com/app/leads/0b7e…"
}
```

- `contacts` lists the company's contacts. Contacts that are suppressed or marked invalid are left out.
- `decision_maker` is present only when the person was **verified**. Otherwise it is `null`.
- `crm_status` is one of `new`, `reviewed`, `qualified`, `ready_for_outreach`, `contacted`, `replied`, `meeting_scheduled`, `won`, `lost` or `do_not_contact`.
- Payloads never include data sources or costs.
- Sample (demo) clients are never sent.

### `data` for each event

| Event | `data` |
| --- | --- |
| `lead.qualified` | `{ "lead": <lead> }` |
| `lead.status_changed` | `{ "lead": <lead>, "from": "new", "to": "contacted", "via": "app" \| "bulk" \| "outreach" \| "webhook" }` |
| `outreach.sent` | `{ "lead": <lead>, "channel": "whatsapp" \| "email", "to": "<address or number>", "subject": "<email only>" }` |
| `campaign.finished` | `{ "campaign": { "id", "name", "status", "is_demo", "url", "stats": { "target", "unique_leads", "qualified", "ready", "high_priority", "contacts_found", "verified_emails" } } }` |
| `webhook.test` | `{ "lead": <sample lead>, "test": true }` |

### Delivery and retries

- Reply with any **2xx** status within **10 seconds**. Any other status, a timeout or a redirect counts as a failure.
- A failed event is tried up to **6 times**, about 30 s, 2 min, 8 min, 32 min and 2 h apart. After that it is marked failed, and you can send it again from **Settings → Integrations**.
- After **15 failed attempts in a row**, the endpoint is switched off and the workspace admins are notified. Turn it back on after fixing the URL.
- Rasd sends events only to public addresses. Internal and private addresses are refused, both when you add the URL and on every delivery.
- Events can arrive more than once and out of order. Use `X-Rasd-Delivery` to drop repeats, and `created_at` to order them.

---

<a id="verify"></a>
## 2. Verifying the signature

Use the **raw** request body, exactly the bytes you received, not re-serialised JSON. Then:

1. Reject the request if `X-Rasd-Timestamp` is more than 5 minutes from now.
2. Compute `sha256=` + hex(HMAC-SHA256(secret, timestamp + "." + body)).
3. Compare it with `X-Rasd-Signature` in constant time.

The secret starts with `whsec_`. It is shown once, when you add the endpoint or generate a new secret. Generating a
new one stops the old one at once, in both directions.

### Node.js (Express)

```js
const crypto = require("crypto");
const express = require("express");
const SECRET = process.env.RASD_WEBHOOK_SECRET;

function verify(raw, timestamp, signature) {
  if (!timestamp || !signature) return false;
  if (Math.abs(Date.now() / 1000 - Number(timestamp)) > 300) return false;
  const expected = "sha256=" + crypto.createHmac("sha256", SECRET).update(`${timestamp}.`).update(raw).digest("hex");
  const a = Buffer.from(expected), b = Buffer.from(signature);
  return a.length === b.length && crypto.timingSafeEqual(a, b);
}

const app = express();
app.post("/rasd", express.raw({ type: "application/json" }), (req, res) => {
  if (!verify(req.body, req.get("X-Rasd-Timestamp"), req.get("X-Rasd-Signature"))) return res.sendStatus(401);
  const event = JSON.parse(req.body.toString("utf8"));
  // … use event.data, remember req.get("X-Rasd-Delivery") to skip repeats
  res.sendStatus(204);
});
app.listen(3000);
```

### Python (Flask)

```python
import hashlib, hmac, os, time
from flask import Flask, abort, request

SECRET = os.environ["RASD_WEBHOOK_SECRET"].encode()
app = Flask(__name__)

def verify(raw: bytes, timestamp: str | None, signature: str | None) -> bool:
    if not timestamp or not signature or abs(time.time() - int(timestamp)) > 300:
        return False
    expected = "sha256=" + hmac.new(SECRET, timestamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), signature.encode())

@app.post("/rasd")
def rasd():
    raw = request.get_data()  # the raw bytes, before any JSON parsing
    if not verify(raw, request.headers.get("X-Rasd-Timestamp"), request.headers.get("X-Rasd-Signature")):
        abort(401)
    event = request.get_json()
    # … use event["data"]
    return "", 204
```

---

<a id="inbound"></a>
## 3. Sending a status back (inbound)

Each endpoint has its own inbound URL, shown in **Settings → Integrations**:

```
POST https://rasdclients.com/api/v1/hooks/<endpoint id>
Content-Type: application/json
X-Rasd-Timestamp: <unix seconds now>
X-Rasd-Signature: sha256=<HMAC-SHA256(secret, timestamp + "." + raw body)>
```

Sign it with the same secret and the same method as the events. No session cookie or login is needed.

```json
{
  "lead_id": "0b7e…",
  "crm_status": "meeting_scheduled",
  "note": "Demo booked for Tuesday",
  "follow_up_at": "2026-11-12T09:00:00Z"
}
```

- Identify the client with `lead_id`, which is `data.lead.id` from an event, or with `domain`, the client's website.
- Send at least one of `crm_status`, `note` or `follow_up_at`. Setting `follow_up_at` to `null` clears the follow-up date.
- Only clients of the endpoint's own workspace can be updated.
- `do_not_contact` cannot be set or lifted from an integration. Do that in Rasd itself.
- The change appears in the client's timeline, marked as coming from the integration. Your other endpoints receive `lead.status_changed` with `"via": "webhook"`. The endpoint that sent the change does **not** receive it back, so your workflow cannot loop.
- Each signed request is accepted once. A retry needs a fresh timestamp and signature, which the n8n workflow below
  does on every run.
- The limit is 60 requests per minute per endpoint.

| Status | `error.code` | Meaning |
| --- | --- | --- |
| 200 | | Updated |
| 401 | `invalid_signature` / `stale_timestamp` | A wrong secret or body, or a timestamp more than 5 minutes off |
| 401 | `replayed` | The same signed request was already received. Sign every request, retries included, when you send it |
| 403 | `endpoint_inactive` | The endpoint is switched off in Rasd |
| 403 | `workspace_suspended` | The workspace is suspended |
| 404 | `not_found` / `lead_not_found` | An unknown endpoint, or no such client in this workspace |
| 409 | `do_not_contact_locked` | Do-not-contact can only be changed in Rasd |
| 413 | `too_large` | The body is over 16 KB |
| 422 | `invalid_body` | A missing `lead_id`/`domain`, an unknown `crm_status`, or nothing to update |
| 429 | `rate_limited` | Too many requests. Wait a minute and try again |

Errors look like `{"error": {"code": "...", "message": "..."}}`.

---

<a id="n8n"></a>
## 4. n8n: a ready-to-import workflow

The workflow below does four things:

1. It receives `lead.qualified`.
2. It verifies the signature.
3. It gives you a placeholder step for your CRM.
4. It sends `crm_status: "reviewed"` back to Rasd.

### Setup

1. **Allow `crypto` in Code nodes.** On self-hosted n8n, set `NODE_FUNCTION_ALLOW_BUILTIN=crypto`. n8n Cloud already allows it.
2. **Import the workflow.** In n8n, choose **Workflows → Import from File / Paste**, then paste the JSON below.
3. **Add your secret.** In the two Code nodes, replace `whsec_REPLACE_ME` with your secret, or better, read it from an n8n variable or credential.
4. **Add the inbound URL.** In the **Send status to Rasd** node, replace `https://rasdclients.com/api/v1/hooks/REPLACE_ENDPOINT_ID` with your inbound URL.
5. **Connect the endpoint in Rasd.** Activate the workflow and copy the **Production URL** of the *Rasd webhook* node. In Rasd, go to **Settings → Integrations**, add that URL with **A client qualified** selected, then press **Send test event**.

The *Rasd webhook* node keeps the raw body (`Raw Body` option), because the signature is computed over the exact
bytes Rasd sent. Replace the *Your CRM* node with your own step, such as HubSpot, Pipedrive, Google Sheets or
Airtable.

```json
{
  "name": "Rasd → CRM (signed)",
  "nodes": [
    {
      "parameters": {
        "httpMethod": "POST",
        "path": "rasd",
        "responseMode": "onReceived",
        "options": { "rawBody": true }
      },
      "id": "a1",
      "name": "Rasd webhook",
      "type": "n8n-nodes-base.webhook",
      "typeVersion": 2,
      "position": [0, 0],
      "webhookId": "rasd-lead-qualified"
    },
    {
      "parameters": {
        "mode": "runOnceForEachItem",
        "jsCode": "const crypto = require('crypto');\nconst SECRET = 'whsec_REPLACE_ME';\nconst h = $json.headers;\nconst ts = h['x-rasd-timestamp'];\nconst sig = h['x-rasd-signature'] || '';\nconst raw = (await this.helpers.getBinaryDataBuffer($itemIndex, 'data')).toString('utf8');\nif (!ts || Math.abs(Date.now() / 1000 - Number(ts)) > 300) throw new Error('Rasd: stale or missing timestamp');\nconst expected = 'sha256=' + crypto.createHmac('sha256', SECRET).update(ts + '.' + raw).digest('hex');\nif (expected.length !== sig.length || !crypto.timingSafeEqual(Buffer.from(expected), Buffer.from(sig))) throw new Error('Rasd: bad signature');\nconst event = JSON.parse(raw);\nreturn { json: { delivery: h['x-rasd-delivery'], event: event.event, lead: event.data.lead } };"
      },
      "id": "a2",
      "name": "Verify signature",
      "type": "n8n-nodes-base.code",
      "typeVersion": 2,
      "position": [220, 0]
    },
    {
      "parameters": {
        "conditions": {
          "options": { "caseSensitive": true, "typeValidation": "strict" },
          "conditions": [
            {
              "leftValue": "={{ $json.event }}",
              "rightValue": "lead.qualified",
              "operator": { "type": "string", "operation": "equals" }
            }
          ],
          "combinator": "and"
        }
      },
      "id": "a3",
      "name": "Is lead.qualified?",
      "type": "n8n-nodes-base.if",
      "typeVersion": 2,
      "position": [440, 0]
    },
    {
      "parameters": {},
      "id": "a4",
      "name": "Your CRM (replace me)",
      "type": "n8n-nodes-base.noOp",
      "typeVersion": 1,
      "position": [660, -100]
    },
    {
      "parameters": {
        "mode": "runOnceForEachItem",
        "jsCode": "const crypto = require('crypto');\nconst SECRET = 'whsec_REPLACE_ME';\nconst lead = $('Verify signature').item.json.lead;\nconst body = JSON.stringify({ lead_id: lead.id, crm_status: 'reviewed', note: 'Added to CRM by n8n' });\nconst ts = String(Math.floor(Date.now() / 1000));\nconst signature = 'sha256=' + crypto.createHmac('sha256', SECRET).update(ts + '.' + body).digest('hex');\nreturn { json: { body, ts, signature } };"
      },
      "id": "a5",
      "name": "Sign status update",
      "type": "n8n-nodes-base.code",
      "typeVersion": 2,
      "position": [880, -100]
    },
    {
      "parameters": {
        "method": "POST",
        "url": "https://rasdclients.com/api/v1/hooks/REPLACE_ENDPOINT_ID",
        "sendHeaders": true,
        "headerParameters": {
          "parameters": [
            { "name": "Content-Type", "value": "application/json" },
            { "name": "X-Rasd-Timestamp", "value": "={{ $json.ts }}" },
            { "name": "X-Rasd-Signature", "value": "={{ $json.signature }}" }
          ]
        },
        "sendBody": true,
        "contentType": "raw",
        "rawContentType": "application/json",
        "body": "={{ $json.body }}",
        "options": {}
      },
      "id": "a6",
      "name": "Send status to Rasd",
      "type": "n8n-nodes-base.httpRequest",
      "typeVersion": 4.2,
      "position": [1100, -100]
    }
  ],
  "connections": {
    "Rasd webhook": { "main": [[{ "node": "Verify signature", "type": "main", "index": 0 }]] },
    "Verify signature": { "main": [[{ "node": "Is lead.qualified?", "type": "main", "index": 0 }]] },
    "Is lead.qualified?": { "main": [[{ "node": "Your CRM (replace me)", "type": "main", "index": 0 }], []] },
    "Your CRM (replace me)": { "main": [[{ "node": "Sign status update", "type": "main", "index": 0 }]] },
    "Sign status update": { "main": [[{ "node": "Send status to Rasd", "type": "main", "index": 0 }]] }
  },
  "settings": { "executionOrder": "v1" }
}
```

### Notes

- The *Sign status update* node signs the **exact string** that the *Send status to Rasd* node sends. Do not let the HTTP node rebuild the JSON, because that changes the bytes and breaks the signature.
- With `responseMode: onReceived`, n8n answers Rasd with 200 at once, and a bad signature only stops the workflow run. To make Rasd retry on your errors as well, switch to a *Respond to Webhook* node and answer 401 or 500 yourself.
- Zapier and Make work the same way: receive the JSON, verify the headers in a code step, and use an HTTP step with the same signing to send a status back.
