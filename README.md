# OutboundAI – Multi-Tenant AI Voice Calling Platform

[![Python](https://img.shields.io/badge/Python-3.11-blue)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-backend-009688)](https://fastapi.tiangolo.com/)
[![LiveKit](https://img.shields.io/badge/LiveKit-voice%20agents-5B5BD6)](https://livekit.io/)
[![Supabase](https://img.shields.io/badge/Supabase-database-3ECF8E)](https://supabase.com/)
[![Gemini](https://img.shields.io/badge/Gemini-Live%20Voice-7C3AED)](https://deepmind.google/technologies/gemini/)

OutboundAI is a enterprise-grade, multi-tenant white-label AI voice calling platform designed for automated inbound reception and outbound appointment scheduling campaigns. The platform combines a FastAPI backend administration panel, real-time LiveKit audio streaming, Google Gemini live voice integration, SIP trunking, a multi-tenant billing engine with automated wallet gating, and central credential pooling.

---

## Overview

OutboundAI is designed for enterprise SaaS agencies looking to deploy dedicated voice AI agents for their clients.

*   **AI Voice Calling**: Real-time voice agents powered by Google Gemini Live and LiveKit, facilitating natural conversations with multi-language and Hindi language support.
*   **Multi-Tenant SaaS**: Structured multi-tenant workspace isolation separating tenants, agents, campaigns, call logs, and configurations.
*   **White-Label Architecture**: Full customization of brand name, favicon, logos, website links, and primary color assets.
*   **API Pool**: Centralized provider key manager allowing Super Admins to allocate credentials securely without exposing sensitive keys to tenants.
*   **Managed vs. BYOK Mode**: Scopes tenants under either Managed Mode (routing call services dynamically to central admin keys) or BYOK Mode (tenants providing their own keys).
*   **Billing & Wallet Engine**: Dynamic wallet balance gating with automated debits for attempts, connects, and minutes. Includes low balance limits and automatic ledger entries.

---

## Key Features

### AI Calling
*   **Outbound Calling**: Dispatch voice calls using LiveKit SIP integrations.
*   **Inbound AI Receptionist**: Automatic call answering and context resolution powered by a separate inbound worker (`inbound.py`).
*   **Simulated Calls**: Local browser-based audio sandbox to test agents without spending SIP or model credits.
*   **Call Recording**: Audio call recording links attached to call logs when available.
*   **Live Transcript**: Real-time websocket-derived call transcripts displayed in the browser.
*   **Campaign Calls**: Scheduled batch outbound campaigns backed by APScheduler.
*   **Call Logs**: Filterable ledgers displaying duration, direction, status, outcome, reason, and recording links.

### AI Agent
*   **Gemini Live**: Low-latency bidirectional audio streaming using Google Gemini.
*   **Multi-Language Support**: Prompt mirroring facilitating conversations in Hindi and other regional dialects.
*   **Prompt System**: Scoped workspace prompts and profile overrides.
*   **Agent Profiles**: Configure customizable profiles with distinct names, voices, models, defaults, and tools.
*   **Tool Calling**: Gemini-grounded tools including availability checking, appointment booking, contact memory, SMS/email notifications, and human transfers.

### CRM & Appointments
*   **Contact Memory**: Persistent context helpers (`lookup_contact`, `remember_details`) to store customer attributes across sessions.
*   **Appointment Booking**: Real-time booking slots verified against local Supabase databases.
*   **Google Calendar**: Bounded, service-account-based checks and event creation.
*   **Email Confirmation**: Custom SMTP transactional templates sent automatically on bookings.
*   **SMS Confirmation**: Twilio-integrated outbound booking texts.

### SaaS Platform
*   **Multi Tenant Scope**: Automatic request context middleware gating settings, logs, and billing.
*   **Tenant Branding**: Customizable theme config (logos, favicon, primary/secondary colors).
*   **White Label**: Independent tenant-facing URLs and dashboards.
*   **Authentication**: Scoped roles (`SUPER_ADMIN`, `TENANT_ADMIN`, `TENANT_USER`) backed by Supabase.
*   **Tenant Isolation**: Thread-safe database connection isolation mapping credentials and tables.

### Billing System
The platform implements a complete transactional billing engine:

*   **Wallet Balance**: Managed credits checked before call dispatches or campaign dispatches.
*   **Wallet Transactions**: Financial transaction records logged to `wallet_transactions`.
*   **Attempt Charges**: Flat-rate fees debited immediately when a call is initiated.
*   **Connected Call Charges**: Flat-rate fees debited when the recipient answers.
*   **Per-Minute Billing**: Minute-rounded rates calculated when call sessions conclude.
*   **Usage Metering**: Aggregated counters by month (`usage_meters`) logging outbound attempts, connections, call minutes, email dispatches, and SMS dispatches.
*   **Wallet Top-up**: Demo top-up controls on the billing dashboard.
*   **Billing Analytics**: Dashboard KPIs reflecting monthly revenues, spending distributions, and remaining credits.
*   **Low Balance Protection**: Gated outbound features blocking calls when balance dips below threshold.
*   **402 Payment Required**: HTTP bubble-up error code returned to API clients when the wallet is depleted.
*   **Automatic Billing Flow**: Non-blocking background tasks finalizing deductions and logging ledgers.

---

## API Pool Architecture

The API Pool architecture permits central administration of upstream credentials, letting tenants run in Managed billing mode while bypassing direct credential exposure.

```
          [ Super Admin ]
                 │
                 ▼
       ┌──────────────────┐
       │ Create API Pools │
       └─────────┬────────┘
                 │
                 ▼
     ┌──────────────────────┐
     │ Assign Pool to Client│
     └───────────┬──────────┘
                 │
                 ▼
          [ Tenant Client ]
                 │
       ┌─────────┴─────────┐
       ▼                   ▼
┌──────────────┐   ┌──────────────┐
│ Managed Mode │   │  BYOK Mode   │
└──────┬───────┘   └──────┬───────┘
       │                  │
       ▼                  ▼
┌──────────────┐   ┌──────────────┐
│  Pool Keys   │   │  Local Keys  │
└──────┬───────┘   └──────┬───────┘
       │                  │
       └─────────┬────────┘
                 │
                 ▼
      ┌────────────────────┐
      │Credential Resolver │
      └──────────┬─────────┘
                 │
     ┌───────────┼───────────┬───────────┐
     ▼           ▼           ▼           ▼
 ┌──────┐    ┌──────┐    ┌──────┐    ┌──────┐
 │Gemini│    │LiveKit│   │ SIP  │    │ SMTP │
 └──────┘    └──────┘    └──────┘    └──────┘
```

### Credential Resolution
The resolver resolves credentials dynamically using the following hierarchical precedence:
1.  **BYOK Mode**: Checks tenant settings only. If no local credential is found in `settings`, it fails immediately, preventing leakage.
2.  **Managed Mode**: 
    *   Checks if a custom **Pool Assignment** exists for the tenant and provider.
    *   If no assignment exists, it falls back to the **Default Active Pool Key** designated by the Super Admin.
    *   If no default pool key exists, it falls back to local database settings.
    *   If those are absent, it falls back to **System Defaults** (`DEFAULT_TENANT_ID` configuration).

### Deletion & Disabling Safety Gates
*   **Deletion Protection**: If an API Pool key is assigned to one or more tenants, database triggers block deletion and raise a validation error.
*   **Disabling Protection**: Disabling active pool keys that are currently mapped to tenants is blocked until they are reassigned.
*   **Default Protection**: Unsetting or deleting a default pool key is blocked unless a new key is promoted to default first.

---

## Managed vs BYOK

The platform isolates billing models based on the tenant's chosen billing mode:

| Feature | Managed Mode | BYOK (Bring Your Own Key) Mode |
| :--- | :--- | :--- |
| **Credentials Used** | Central Admin keys in the API Pool | Custom keys entered by the tenant |
| **Wallet Gating** | Active (attempt, connect, minutes debited) | Bypassed (no wallet deductions apply) |
| **Key Management** | Controlled by Super Admin | Controlled by Tenant Admin |
| **Settings Interface** | Read-only routing tables | Editable configuration panels |
| **Health Checks** | Verified by Super Admin | Tested by Tenant Admin |

*   **Runtime Behavior**: When an outbound call is dispatched under Managed Mode, the call attempts are audited against the tenant's wallet. Under BYOK, the resolver bypasses the wallet check, fetches local client keys, and dispatches the call.

---

## Billing Flow

```
   [ Outbound Call Init ]
              │
              ▼
    ┌───────────────────┐
    │ Wallet check > 0? ├─── No ───► [ 402 Blocked ]
    └─────────┬─────────┘
              │ Yes
              ▼
    ┌───────────────────┐
    │ Debit Attempt Fee │
    └─────────┬─────────┘
              │
              ▼
    ┌───────────────────┐
    │ Call Connects?    ├─── No ───► [ Finish Session ]
    └─────────┬─────────┘
              │ Yes
              ▼
    ┌───────────────────┐
    │ Debit Connect Fee │
    └─────────┬─────────┘
              │
              ▼
     [ Call Active... ]
              │
              ▼
      [ Call Disconnect ]
              │
              ▼
    ┌───────────────────┐
    │ Calculate Minutes │
    └─────────┬─────────┘
              │
              ▼
    ┌───────────────────┐
    │ Debit Minute Fee  │
    └─────────┬─────────┘
              │
              ▼
    ┌───────────────────┐
    │ Log Transaction   │
    └─────────┬─────────┘
              │
              ▼
    ┌───────────────────┐
    │ Update Usage &    │
    │ Billing Analytics │
    └───────────────────┘
```

1.  **Wallet Check**: Verified at call startup. If balance is zero or less, the system blocks the call and returns `402 Payment Required`.
2.  **Attempt Charge**: Flat fee (e.g. Rs 1.50) debited instantly from the tenant's wallet and logged.
3.  **Connection Charge**: If the recipient picks up, the connection fee (e.g. Rs 2.00) is debited.
4.  **Per-Minute Charge**: Billed on finalization. Minutes are rounded up (`math.ceil`) and debited.
5.  **Ledger Logging**: Background tasks insert ledger entries into `wallet_transactions` and update monthly metrics in `usage_meters`.

---

## Multi-Tenant Architecture

The platform architecture is designed with isolated scopes to guarantee data security and clear delegation of authority:

```
                  [ OutboundAI Platform ]
                             │
                      [ Super Admin ]
                             │
                ┌────────────┴────────────┐
                ▼                         ▼
            [ Tenant A ]              [ Tenant B ]
                │                         │
          ┌─────┴─────┐             ┌─────┴─────┐
          ▼           ▼             ▼           ▼
       [ Users ]   [ CRM ]       [ Users ]   [ CRM ]
          │           │             │           │
          ▼           ▼             ▼           ▼
      [ Wallet ]   [ Call ]      [ Wallet ]   [ Call ]
          │        [ Sess ]         │        [ Sess ]
          ▼           │             ▼           │
       [Usage]        ▼          [Usage]        ▼
       [Meter]   [Appoint]       [Meter]   [Appoint]
```

*   **Tenant Isolation**: All operations are scoped using a thread-safe context manager. Backend queries use tenant variables to ensure that logs, appointments, users, and credentials remain invisible to other tenants.

---

## Dashboard Overview

### Tenant Dashboard (`ui/index.html`)
*   **Dashboard**: High-level KPIs, connection statuses, call logs feed.
*   **Calls Workspace**: Console for single dispatches, campaigns, logs, transcripts.
*   **CRM**: Filterable directory of customer profiles and interaction memory.
*   **Appointments**: Calendar ledger showcasing scheduled bookings and outcomes.
*   **Analytics**: Call minutes usage, connection rates, booking conversions.
*   **Billing & Wallet**: Balance details, payment ledger, top-up terminal, and billing mode controls.
*   **Settings Hub**: Access panels for LiveKit, Gemini, SIP, SMTP, Twilio, Google Calendar, and S3.
*   **Admin Console**: AI Prompt controls and Agent Profile configurator.

### Super Admin Dashboard (`ui/admin.html`)
*   **Tenants Workspace**: Search, create, edit, suspend, activate, or archive tenants.
*   **API Pool Manager**: Register, update, delete, or test central provider keys.
*   **Tenant Assignment**: Map specific pool credentials to Managed tenants.
*   **Pricing Console**: Set global platform signup credits, attempt fees, connection fees, and per-minute rates.
*   **Activity Logs**: View audit trails of actions taken on the platform.
*   **System Health**: Check connectivity of services, SMTP, and scan logs.

---

## Folder Structure

```
OutboundAI/
│
├── server.py              # FastAPI server, REST routers, and middleware
├── agent.py               # Outbound voice worker (LiveKit + Gemini audio)
├── inbound.py             # Inbound voice receptionist worker
├── tools.py               # Realtime voice tool definitions for Gemini
├── db.py                  # Supabase database access layer and contexts
├── billing.py             # Wallet ledger logic and API pooling engine
├── gcal.py                # Google Calendar scheduling helper
├── email_manager.py       # SMTP email layout and template renderer
├── prompts.py             # Realtime base prompt configuration
│
├── billing_schema.sql     # SQL script creating billing & API pool tables
├── supabase_schema.sql    # Base platform SQL script
├── Dockerfile             # Container configuration
├── render.yaml            # Render deployment configuration
├── start.sh               # Shell script executing server + workers
│
└── ui/                    # Static Webapp UI dashboards
    ├── index.html         # Tenant client dashboard SPA
    └── admin.html         # Super Admin platform dashboard
```

---

## Database Schema

Important database tables defined in the schema and utilized in the codebase:

*   **`wallet_transactions`**: Financial records storing type, event, amount, reference links, and balances.
*   **`api_pool`**: Central provider keys storing credentials, defaults, and health stats.
*   **`tenant_api_assignments`**: Mappings from tenants to central keys.
*   **`usage_meters`**: Aggregated monthly usage metrics.
*   **`tenants`**: Tenant settings, configurations, branding metadata, and balances.
*   **`users`**: Platform user accounts.
*   **`appointments`**: Booked appointments.
*   **`campaigns`**: Scheduled outbound tasks.
*   **`crm_contacts`**: Persistent contact memory database.
*   **`call_sessions`**: Call records showing outcomes, logs, and metadata.
*   **`call_transcripts`**: Conversation logs.
*   **`error_logs`**: Platform exceptions database.
*   **`settings`**: Scoped tenant configurations.

---

## API Endpoints

### Super Admin API Pool & Tenant Mappings
*   `POST /api/super-admin/api-pool` - Add central API key.
*   `GET /api/super-admin/api-pool` - List all pool keys.
*   `GET /api/super-admin/api-pool/{pool_id}` - Retrieve details of a pool key.
*   `PUT /api/super-admin/api-pool/{pool_id}` - Update credentials or parameters.
*   `DELETE /api/super-admin/api-pool/{pool_id}` - Safely remove a pool key.
*   `POST /api/super-admin/api-pool/{pool_id}/health` - Trigger manual health check.
*   `POST /api/super-admin/api-pool/health` - Check health of all active keys.
*   `GET /api/super-admin/api-pool/health/summary` - View aggregate health report.
*   `POST /api/super-admin/tenants/{tenant_id}/api-pool/assign` - Map key to tenant.
*   `POST /api/super-admin/tenants/{tenant_id}/api-pool/unassign` - Unmap key/restore defaults.
*   `GET /api/super-admin/tenants/{tenant_id}/api-pool` - Get current tenant pool mappings.

### Billing & Wallet APIs
*   `GET /api/billing/transactions` - Retrieve tenant ledger records.
*   `GET /api/billing/usage` - Retrieve tenant monthly usage summary.
*   `GET /api/billing/usage/aggregated` - Retrieve aggregated monthly and lifetime metrics.
*   `POST /api/tenant/billing-mode` - Switch tenant mode between MANAGED and BYOK.
*   `POST /api/wallet/add` - Top-up wallet (demo mode).
*   `POST /api/super-admin/tenants/{tenant_id}/wallet/add` - Super Admin credit top-up.
*   `POST /api/super-admin/tenants/{tenant_id}/wallet/deduct` - Super Admin credit debit.

### Core Platform APIs
*   `POST /api/call` - Initiate outbound call dispatch.
*   `POST /api/inbound/dispatch` - Handle incoming call webhook.
*   `POST /api/simulate-call` - Trigger browser audio simulation call.
*   `GET /api/agent-profiles` - Fetch custom voice agent profiles.
*   `POST /api/settings` - Save integrations setup settings.

---

## Tech Stack

*   **Backend**: Python, FastAPI, APScheduler
*   **Database & Auth**: Supabase, PostgreSQL
*   **Audio Streaming**: LiveKit Python SDK
*   **AI Engine**: Google Gemini Live (audio-to-audio websocket)
*   **Integrations**: Google Calendar API, Twilio (SMS), SMTP Mailer
*   **Frontend**: Vanilla HTML5, CSS3, JavaScript (ES6), Chart.js
*   **Deployment**: Docker, Render, Railway

---

## Installation

### 1. Clone & Set Up Virtual Environment
```bash
git clone https://github.com/your-repo/outboundai.git
cd outboundai
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2. Configure Environment Variables
Copy `.env.example` to `.env` and fill in your Supabase, LiveKit, and Google Gemini parameters:
```bash
cp .env.example .env
```

### 3. Initialize Database Schema
Run the SQL migration scripts in your Supabase SQL Editor:
1.  Run `supabase_schema.sql` (Creates core tables).
2.  Run `billing_schema.sql` (Adds additive billing, transactions, API pool, and usage tables).

### 4. Start Server and Workers
Run the FastAPI web console:
```bash
uvicorn server:app --reload --port 8000
```
Start the outbound caller worker:
```bash
python agent.py dev
```
Start the inbound receptionist worker:
```bash
python inbound.py dev
```

---

## Deployment

### Docker
```bash
docker build -t outboundai .
docker run -p 8000:8000 --env-file .env outboundai
```

### Render / Railway
Both platforms read the configuration in `render.yaml` or `Dockerfile`:
1.  Set the start command to `bash start.sh`.
2.  Populate environment variables inside the dashboard console.

---

## Environment Variables

### Core Configuration
*   `PORT`: FastAPI server port.
*   `SUPER_ADMIN_EMAILS`: Comma-separated admin emails.
*   `DEFAULT_TENANT_ID`: default tenant uuid.

### AI Engine (Gemini)
*   `GOOGLE_API_KEY`: API key.
*   `GEMINI_MODEL`: Realtime model name.
*   `GEMINI_TTS_VOICE`: Realtime voice selection.

### Audio & Telephony (LiveKit / SIP)
*   `LIVEKIT_URL`: LiveKit websocket url.
*   `LIVEKIT_API_KEY`: LiveKit key.
*   `LIVEKIT_API_SECRET`: LiveKit secret.
*   `OUTBOUND_TRUNK_ID`: SIP trunk identifier.

### Database
*   `SUPABASE_URL`: Project URL.
*   `SUPABASE_SERVICE_KEY`: Service role credential.

---

## Security

*   **Tenant Isolation**: Isolated request scoping prevents cross-tenant access.
*   **API Pool Security**: Keys are stored encrypted in the database. Tenants never see or access them.
*   **BYOK Isolation**: When a tenant is switched to BYOK, call routing bypasses the API Pool entirely.
*   **Wallet Protection**: Calls are locked the instant balance hits 0, avoiding credit overruns.

---

## Testing & Verification

The platform contains dedicated verification scripts to check system rules:

*   **`verify_features.py`**: Runs checks for deleting default active keys, tenant assignment, resolved settings, and blocks call dispatches with a 402 code on zero balance.
*   **`verify_billing_runtime.py`**: Tests outbound attempts, finalizations (connection + minutes billing), usage increments, and BYOK isolation.

To execute the test suites:
```bash
python C:\Users\ratho\.gemini\antigravity-ide\brain\479eb371-8bfb-488a-950c-5f2bb2905402\scratch\verify_features.py
python C:\Users\ratho\.gemini\antigravity-ide\brain\479eb371-8bfb-488a-950c-5f2bb2905402\scratch\verify_billing_runtime.py
```

---

## Screenshots

Below are placeholders representing key layouts of the OutboundAI interface:

### Dashboard
![Dashboard](/docs/screenshots/dashboard.png)

### Billing & Wallet
![Billing](/docs/screenshots/billing.png)

### API Pool
![API Pool](/docs/screenshots/api-pool.png)

### Setup & Integrations
![Setup](/docs/screenshots/setup-integrations.png)

---

## License

OutboundAI is private proprietary software. All rights reserved.
