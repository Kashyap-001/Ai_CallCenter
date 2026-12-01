# Full Install Guide — Kashyap AI Call Center

Step-by-step, start to finish: system prerequisites → module install →
configuration → going live. For day-to-day usage/troubleshooting after
you're live, see `GUIDE.md`.

## Step 1 — Odoo apps must be present

This module depends on the following. Odoo installs them automatically as
dependencies, but installing them yourself first lets you catch errors
early:

- `base_setup`
- `mail`
- `im_livechat` (Live Chat)
- `crm` (CRM)
- `sale_management` (Sales)
- `resource`

No Enterprise apps needed — this module is Community-only. WhatsApp talks
directly to Meta's Cloud API; support tickets use this module's own
ticket model, not Odoo Helpdesk.

## Step 2 — Python package: `requests`

Required. Odoo core already depends on `requests`, so on a normal install
this is already satisfied. Only check it on a stripped-down/custom Python
environment:

```bash
python3 -c "import requests" && echo OK
```

If that fails: `pip3 install requests`

## Step 3 — Optional: local embeddings (`fastembed`)

Only needed if you'll enable **local** knowledge-base embeddings later
(Settings → Embedding Provider = "Local"). Skip if you'll use an external
embeddings API or no embeddings at all.

```bash
pip3 install -r requirements.txt
```

If pip refuses due to an externally-managed environment (PEP 668):

```bash
pip3 install --break-system-packages -r requirements.txt
```

On Odoo.sh: add `fastembed==0.8.0` to your repo's own `requirements.txt` —
the build step installs it, no server access needed. The embedding model
(~500MB) downloads once on first Settings save with "Local" selected, not
on install.

## Step 4 — Network access

The Odoo server needs outbound HTTPS access to:

- Your LLM provider's API (Anthropic / OpenAI / Google / Azure OpenAI /
  OpenRouter / OpenCode Zen / your own self-hosted endpoint).
- `graph.facebook.com` — only if enabling the WhatsApp channel.

## Step 5 — Get your credentials ready

Have these on hand before you start configuring, so the process isn't
interrupted:

- **LLM API key** for whichever provider you're using (see the provider
  table in `README.md`) — bring your own paid/production-grade model,
  not a free tier, for reliable production use.
- **Meta WhatsApp Business Cloud API** credentials, if using WhatsApp:
  Phone Number ID, permanent Access Token, and a Verify Token string you
  choose yourself.

## Step 6 — Install the module

1. Copy the `kashyap_ai_callcenter` folder into your custom addons path.
2. Update the apps list (**Apps → Update Apps List**).
3. Search **"Kashyap AI Call Center"** and click **Install**.
   (Or via CLI: `odoo-bin -d YOUR_DB --addons-path=... -i kashyap_ai_callcenter --stop-after-init`)
4. Optional: load demo data (4 sample conversations, quote, ticket, lead)
   to explore the module risk-free — demo data ships with the AI disabled.

## Step 7 — Assign yourself access

Go to **Settings → Users → [your user] → AI Call Center** and check
**Manager: configure AI agent** (needed to reach Settings and API keys).

## Step 8 — Configure the LLM provider

Go to **AI Call Center → Configuration → Settings** (or **Settings → AI
Call Center**):

1. Set **AI Provider** and enter the **API key** + **model** from Step 5.
2. Provider-specific extras: Azure OpenAI needs Resource Endpoint,
   Deployment Name, API Version. Custom/self-hosted needs the endpoint URL.
3. Leave **Enable AI Call Center** OFF for now — turn it on in Step 12.

## Step 9 — Write the system prompt

In the same Settings page, fill **Business Knowledge / System Prompt**:
company name, what you sell, hours, shipping/return policy, tone of
voice, and any hard rules (e.g. never promise unlisted discounts).

## Step 10 — Set escalation & automation behavior

- **Escalation Confidence Threshold** (default 0.55) — below this, hand
  off to a human.
- **Allow AI to auto-create Quotations / Tickets** — toggle per your risk
  tolerance.
- **Require human approval above amount** — quotes over this value stay
  in draft.
- **Default Support Team** — where AI-created tickets land.
- **Force-Escalation Keywords** — e.g. "lawyer", "fraud", "cancel my
  account" — always hands off regardless of confidence.

## Step 11 — Live Chat setup

1. Create at least one **Live Chat Channel** with operators
   (**Live Chat → Configuration → Channels**).
2. Embed the chat widget on your website (standard Odoo Live Chat step).
3. No extra wiring needed — once AI is enabled with a valid API key,
   Live Chat messages route through automatically.

## Step 12 — WhatsApp setup (optional)

Skip this step if you're not using WhatsApp.

1. In Settings, turn on **Enable WhatsApp Channel** and fill in the
   Phone Number ID, Access Token, and Verify Token from Step 5.
2. In your Meta Developer Console, register this webhook URL:
   `https://YOUR_ODOO_DOMAIN/kashyap/ai_callcenter/whatsapp/webhook`
   — the Verify Token there must match Odoo's exactly.
3. If you'll message customers outside the 24-hour reply window,
   configure a Meta-approved **Re-engagement Template Name** in Settings.

## Step 13 — Test before going live

1. **AI Call Center → Test the AI Agent** — type sample messages, review
   the reply/intent/confidence. This wizard calls the real LLM but never
   creates conversations or sends real messages.
2. Try a few scenarios: a sales question, a support question, an angry
   message with an escalation keyword, and an off-topic/nonsense message.

## Step 14 — Go live

1. Turn **Enable AI Call Center** ON in Settings.
2. Send a real test message via the Live Chat widget or WhatsApp.
3. Check **AI Call Center → Message Queue** — the job should move to
   **Done** within ~2 minutes (or instantly, since new messages trigger
   the queue immediately).
4. Check **AI Call Center → Conversations** for the transcript and any
   quotation/ticket the AI created.
5. Confirm **Settings → Technical → Automation → Scheduled Actions** shows
   the two AI Call Center crons (queue processor, quote follow-up) active.

Done. For ongoing usage, the full menu reference, and troubleshooting, see
`GUIDE.md`.
