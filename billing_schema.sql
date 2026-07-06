-- ════════════════════════════════════════════════════════════════════════════
-- Phase 1: SaaS Billing Architecture — Additive Schema
-- Run AFTER supabase_schema.sql in Supabase Dashboard → SQL Editor
-- ════════════════════════════════════════════════════════════════════════════

-- ── Wallet Transactions (proper financial ledger) ──────────────────────────
CREATE TABLE IF NOT EXISTS wallet_transactions (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    type TEXT NOT NULL,                    -- 'credit' | 'debit'
    event TEXT NOT NULL,                   -- 'call_attempt' | 'connected_call' | 'per_minute' | 'appointment' | 'manual_topup' | 'manual_deduct' | 'signup_credit' | 'inbound_call' | 'sms' | 'email' | 'campaign_call_attempt'
    amount NUMERIC NOT NULL,
    balance_before NUMERIC NOT NULL,
    balance_after NUMERIC NOT NULL,
    description TEXT,
    reference_id TEXT,                     -- call_session_id, appointment_id, campaign_id, etc.
    reference_type TEXT,                   -- 'call_session' | 'appointment' | 'campaign' | 'admin_action'
    created_by TEXT,                       -- user email who triggered it
    created_at TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_wallet_tx_tenant ON wallet_transactions (tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_wallet_tx_event ON wallet_transactions (tenant_id, event);
CREATE INDEX IF NOT EXISTS idx_wallet_tx_ref ON wallet_transactions (reference_id);
ALTER TABLE wallet_transactions DISABLE ROW LEVEL SECURITY;


-- ── API Pool (centralized API key management) ──────────────────────────────
CREATE TABLE IF NOT EXISTS api_pool (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,                    -- "LiveKit Production", "Google Primary"
    provider TEXT NOT NULL,                -- "livekit", "google", "sip", "smtp", "deepgram", "twilio", "calendar"
    credentials JSONB NOT NULL DEFAULT '{}',
    is_default BOOLEAN DEFAULT FALSE,      -- Default pool entry for MANAGED tenants
    is_active BOOLEAN DEFAULT TRUE,
    health_status TEXT DEFAULT 'unknown',   -- 'healthy', 'degraded', 'failed', 'unknown'
    health_checked_at TIMESTAMPTZ,
    health_detail TEXT,
    max_tenants INTEGER,                   -- NULL = unlimited
    tenant_count INTEGER DEFAULT 0,        -- current assigned count
    created_by TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_api_pool_provider ON api_pool (provider, is_active);
ALTER TABLE api_pool DISABLE ROW LEVEL SECURITY;


-- ── Tenant API Assignments (assign pool entries to tenants) ────────────────
CREATE TABLE IF NOT EXISTS tenant_api_assignments (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    pool_id TEXT NOT NULL,
    provider TEXT NOT NULL,                -- denormalized for faster lookups
    assigned_by TEXT,
    assigned_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE (tenant_id, provider)           -- one assignment per provider per tenant
);
CREATE INDEX IF NOT EXISTS idx_tenant_api_assign_tenant ON tenant_api_assignments (tenant_id);
CREATE INDEX IF NOT EXISTS idx_tenant_api_assign_pool ON tenant_api_assignments (pool_id);
ALTER TABLE tenant_api_assignments DISABLE ROW LEVEL SECURITY;


-- ── Usage Meters (monthly usage counters per tenant) ───────────────────────
CREATE TABLE IF NOT EXISTS usage_meters (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    period TEXT NOT NULL,                  -- '2026-06' format (YYYY-MM)
    outbound_calls INTEGER DEFAULT 0,
    inbound_calls INTEGER DEFAULT 0,
    connected_calls INTEGER DEFAULT 0,
    total_call_minutes NUMERIC DEFAULT 0,
    appointments_booked INTEGER DEFAULT 0,
    campaigns_run INTEGER DEFAULT 0,
    sms_sent INTEGER DEFAULT 0,
    emails_sent INTEGER DEFAULT 0,
    ai_minutes NUMERIC DEFAULT 0,
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE (tenant_id, period)
);
CREATE INDEX IF NOT EXISTS idx_usage_meters_tenant ON usage_meters (tenant_id, period DESC);
ALTER TABLE usage_meters DISABLE ROW LEVEL SECURITY;


-- ── Tenants table extensions (additive columns only) ───────────────────────
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS plan_tier_id TEXT DEFAULT 'starter';
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS trial_expires_at TIMESTAMPTZ;
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS payment_due_since TIMESTAMPTZ;
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS auto_suspend_at TIMESTAMPTZ;
ALTER TABLE tenants ADD COLUMN IF NOT EXISTS last_low_balance_alert_at TIMESTAMPTZ;
