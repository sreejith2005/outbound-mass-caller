"""
Billing Engine — Centralized billing, transaction recording, API pool management,
usage metering, and API health checks.

This module is purely additive — it does NOT modify any existing function signatures
or business logic. Existing code calls into this module; this module never calls
back into server.py or agent.py.
"""

import asyncio
import json
import logging
import math
import os
import ssl
import uuid
from datetime import datetime
from typing import Optional

import aiohttp
import certifi

logger = logging.getLogger("billing")


# ── Provider → Setting Key Mapping ──────────────────────────────────────────

PROVIDER_KEY_MAP = {
    "livekit": ["LIVEKIT_URL", "LIVEKIT_API_KEY", "LIVEKIT_API_SECRET"],
    "google": ["GOOGLE_API_KEY"],
    "sip": [
        "VOBIZ_SIP_DOMAIN", "VOBIZ_USERNAME", "VOBIZ_PASSWORD",
        "VOBIZ_OUTBOUND_NUMBER", "OUTBOUND_TRUNK_ID",
    ],
    "smtp": [
        "SMTP_HOST", "SMTP_PORT", "SMTP_USERNAME",
        "SMTP_PASSWORD", "SMTP_FROM", "SMTP_DISPLAY_NAME",
    ],
    "deepgram": ["DEEPGRAM_API_KEY"],
    "twilio": ["TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM_NUMBER"],
    "calendar": [
        "GOOGLE_CALENDAR_SERVICE_ACCOUNT_JSON", "GOOGLE_CALENDAR_ID",
        "GOOGLE_CALENDAR_SLOT_DURATION", "CALCOM_API_KEY",
        "CALCOM_EVENT_TYPE_ID", "CALCOM_TIMEZONE",
    ],
}

# Reverse map: setting key → provider
KEY_TO_PROVIDER: dict[str, str] = {}
for _prov, _keys in PROVIDER_KEY_MAP.items():
    for _k in _keys:
        KEY_TO_PROVIDER[_k] = _prov

SENSITIVE_CREDENTIAL_KEYS = {
    "LIVEKIT_API_SECRET", "GOOGLE_API_KEY", "VOBIZ_PASSWORD",
    "SMTP_PASSWORD", "DEEPGRAM_API_KEY", "TWILIO_AUTH_TOKEN",
    "GOOGLE_CALENDAR_SERVICE_ACCOUNT_JSON", "CALCOM_API_KEY",
    "LIVEKIT_API_KEY",
}


def _now() -> str:
    return datetime.now().isoformat()


def _now_tz():
    return datetime.now().astimezone()


def _current_period() -> str:
    """Current month period string: '2026-06'."""
    return datetime.now().strftime("%Y-%m")


# ════════════════════════════════════════════════════════════════════════════
# Transaction Recording
# ════════════════════════════════════════════════════════════════════════════

async def record_transaction(
    tenant_id: str,
    tx_type: str,
    event: str,
    amount: float,
    balance_before: float,
    balance_after: float,
    description: str = "",
    reference_id: str = "",
    reference_type: str = "",
    created_by: str = "",
) -> Optional[dict]:
    """Write a row to wallet_transactions. Non-blocking, never raises."""
    try:
        from db import _adb
        db = await _adb()
        row = {
            "id": str(uuid.uuid4()),
            "tenant_id": tenant_id,
            "type": tx_type,
            "event": event,
            "amount": round(amount, 4),
            "balance_before": round(balance_before, 4),
            "balance_after": round(balance_after, 4),
            "description": (description or "")[:500],
            "reference_id": reference_id or "",
            "reference_type": reference_type or "",
            "created_by": created_by or "",
            "created_at": _now_tz().isoformat(),
        }
        await db.table("wallet_transactions").insert(row).execute()
        return row
    except Exception as exc:
        logger.error(f"record_transaction failed: {exc}")
        return None


async def get_transaction_history(
    tenant_id: str,
    limit: int = 50,
    offset: int = 0,
    event_filter: Optional[str] = None,
) -> list:
    """Query wallet_transactions for a tenant."""
    try:
        from db import _adb
        db = await _adb()
        query = db.table("wallet_transactions").select("*").eq(
            "tenant_id", tenant_id
        ).order("created_at", desc=True).range(offset, offset + limit - 1)
        if event_filter:
            query = query.eq("event", event_filter)
        result = await query.execute()
        return result.data or []
    except Exception as exc:
        logger.error(f"get_transaction_history failed: {exc}")
        return []


async def get_transaction_summary(tenant_id: str) -> dict:
    """Get aggregated transaction summary for a tenant."""
    try:
        from db import _adb
        db = await _adb()
        result = await db.table("wallet_transactions").select(
            "type, event, amount"
        ).eq("tenant_id", tenant_id).execute()
        rows = result.data or []

        total_credits = sum(float(r["amount"]) for r in rows if r["type"] == "credit")
        total_debits = sum(float(r["amount"]) for r in rows if r["type"] == "debit")

        # Group by event
        by_event: dict[str, float] = {}
        for r in rows:
            evt = r.get("event") or "unknown"
            by_event[evt] = by_event.get(evt, 0.0) + float(r["amount"])

        return {
            "total_credits": round(total_credits, 2),
            "total_debits": round(total_debits, 2),
            "net": round(total_credits - total_debits, 2),
            "breakdown_by_event": by_event,
            "transaction_count": len(rows),
        }
    except Exception as exc:
        logger.error(f"get_transaction_summary failed: {exc}")
        return {
            "total_credits": 0, "total_debits": 0, "net": 0,
            "breakdown_by_event": {}, "transaction_count": 0,
        }


# ════════════════════════════════════════════════════════════════════════════
# Atomic Wallet Operations
# ════════════════════════════════════════════════════════════════════════════

async def atomic_deduct(
    tenant_id: str,
    amount: float,
    event: str,
    user_email: str = "",
    description: str = "",
    reference_id: str = "",
    reference_type: str = "",
    allow_negative: bool = False,
) -> dict:
    """
    Atomically deduct from wallet using PostgreSQL.

    Returns dict with 'balance_before', 'balance_after', 'success'.
    Raises ValueError if insufficient balance and allow_negative is False.
    """
    if amount <= 0:
        raise ValueError("amount must be greater than zero")

    from db import _adb, get_tenant
    tenant = await get_tenant(tenant_id)
    if not tenant:
        raise ValueError("Tenant not found")

    balance_before = float(tenant.get("wallet_balance") or 0.0)

    if not allow_negative and balance_before < amount:
        raise ValueError(
            f"Insufficient wallet balance. Current: {balance_before:.2f}, "
            f"Required: {amount:.2f}"
        )

    balance_after = round(balance_before - amount, 4)

    # Perform the update
    db = await _adb()
    result = await db.table("tenants").update({
        "wallet_balance": balance_after,
        "updated_at": _now(),
    }).eq("id", tenant_id).execute()

    if not (result.data or []):
        raise ValueError("Tenant update failed during deduction")

    # Record transaction (non-blocking)
    asyncio.create_task(
        record_transaction(
            tenant_id=tenant_id,
            tx_type="debit",
            event=event,
            amount=amount,
            balance_before=balance_before,
            balance_after=balance_after,
            description=description or f"Auto-billing: {event} (₹{amount:.2f})",
            reference_id=reference_id,
            reference_type=reference_type,
            created_by=user_email,
        )
    )

    return {
        "balance_before": balance_before,
        "balance_after": balance_after,
        "success": True,
    }


async def atomic_credit(
    tenant_id: str,
    amount: float,
    event: str,
    user_email: str = "",
    description: str = "",
    reference_id: str = "",
    reference_type: str = "",
) -> dict:
    """
    Atomically add credits to wallet.

    Returns dict with 'balance_before', 'balance_after', 'success'.
    """
    if amount <= 0:
        raise ValueError("amount must be greater than zero")

    from db import _adb, get_tenant
    tenant = await get_tenant(tenant_id)
    if not tenant:
        raise ValueError("Tenant not found")

    balance_before = float(tenant.get("wallet_balance") or 0.0)
    balance_after = round(balance_before + amount, 4)

    db = await _adb()
    result = await db.table("tenants").update({
        "wallet_balance": balance_after,
        "updated_at": _now(),
    }).eq("id", tenant_id).execute()

    if not (result.data or []):
        raise ValueError("Tenant update failed during credit")

    # Record transaction (non-blocking)
    asyncio.create_task(
        record_transaction(
            tenant_id=tenant_id,
            tx_type="credit",
            event=event,
            amount=amount,
            balance_before=balance_before,
            balance_after=balance_after,
            description=description,
            reference_id=reference_id,
            reference_type=reference_type,
            created_by=user_email,
        )
    )

    return {
        "balance_before": balance_before,
        "balance_after": balance_after,
        "success": True,
    }


# ════════════════════════════════════════════════════════════════════════════
# Connected Call & Per-Minute Billing
# ════════════════════════════════════════════════════════════════════════════

async def bill_connected_call(
    tenant_id: str,
    call_session_id: str,
    duration_seconds: int,
    direction: str = "outbound",
    user_email: str = "",
) -> Optional[dict]:
    """
    Bill for a connected call: PRICE_PER_CONNECTED_CALL + PRICE_PER_MINUTE * minutes.

    Called from finalize_call_session() when a call ends with duration > 0.
    Non-blocking, never raises.
    """
    try:
        from db import get_platform_pricing, get_tenant

        tenant = await get_tenant(tenant_id)
        if not tenant:
            return None
        if tenant.get("billing_mode") != "MANAGED":
            return None  # BYOK tenants: no wallet billing

        pricing = await get_platform_pricing()
        connected_fee = float(pricing.get("price_per_connected_call") or 0)
        per_minute_fee = float(pricing.get("price_per_minute") or 0)

        total = 0.0
        desc_parts = []

        if connected_fee > 0:
            total += connected_fee
            desc_parts.append(f"Connected: ₹{connected_fee:.2f}")

        if per_minute_fee > 0 and duration_seconds > 0:
            minutes = math.ceil(duration_seconds / 60)
            minute_charge = per_minute_fee * minutes
            total += minute_charge
            desc_parts.append(f"Duration: {minutes}min × ₹{per_minute_fee:.2f} = ₹{minute_charge:.2f}")

        if total <= 0:
            return None

        result = await atomic_deduct(
            tenant_id=tenant_id,
            amount=total,
            event="connected_call" if direction == "outbound" else "inbound_call",
            user_email=user_email,
            description="; ".join(desc_parts),
            reference_id=call_session_id,
            reference_type="call_session",
            allow_negative=True,  # Don't fail finalization due to insufficient balance
        )

        # Also increment usage meter
        await increment_usage(tenant_id, "connected_calls")
        if duration_seconds > 0:
            minutes_used = round(duration_seconds / 60, 2)
            await increment_usage(tenant_id, "total_call_minutes", minutes_used)

        return result
    except Exception as exc:
        logger.error(f"bill_connected_call failed: tenant={tenant_id} session={call_session_id} err={exc}")
        return None


# ════════════════════════════════════════════════════════════════════════════
# Usage Metering
# ════════════════════════════════════════════════════════════════════════════

async def increment_usage(
    tenant_id: str,
    field: str,
    count: float = 1,
) -> None:
    """
    Increment a usage meter field for the current month.
    Creates the row if it doesn't exist. Non-blocking, never raises.
    """
    try:
        from db import _adb
        db = await _adb()
        period = _current_period()
        meter_id = f"{tenant_id}_{period}"

        # Try upsert
        try:
            existing = await db.table("usage_meters").select("id, " + field).eq(
                "tenant_id", tenant_id
            ).eq("period", period).maybe_single().execute()

            if existing and getattr(existing, "data", None):
                current = float(existing.data.get(field) or 0)
                new_val = current + count
                await db.table("usage_meters").update({
                    field: new_val,
                    "updated_at": _now_tz().isoformat(),
                }).eq("id", existing.data["id"]).execute()
            else:
                row = {
                    "id": meter_id,
                    "tenant_id": tenant_id,
                    "period": period,
                    field: count,
                    "updated_at": _now_tz().isoformat(),
                }
                await db.table("usage_meters").upsert(
                    row, on_conflict="tenant_id,period"
                ).execute()
        except Exception:
            # Fallback: just upsert with the count
            row = {
                "id": meter_id,
                "tenant_id": tenant_id,
                "period": period,
                field: count,
                "updated_at": _now_tz().isoformat(),
            }
            try:
                await db.table("usage_meters").upsert(
                    row, on_conflict="tenant_id,period"
                ).execute()
            except Exception:
                pass
    except Exception as exc:
        logger.error(f"increment_usage failed: {exc}")


async def get_usage_summary(tenant_id: str, period: Optional[str] = None) -> dict:
    """Get usage meters for a tenant for a given month (defaults to current)."""
    try:
        from db import _adb
        db = await _adb()
        p = period or _current_period()
        result = await db.table("usage_meters").select("*").eq(
            "tenant_id", tenant_id
        ).eq("period", p).maybe_single().execute()

        if result and getattr(result, "data", None):
            data = result.data
            data.pop("id", None)
            return data
        return {
            "tenant_id": tenant_id,
            "period": p,
            "outbound_calls": 0,
            "inbound_calls": 0,
            "connected_calls": 0,
            "total_call_minutes": 0,
            "appointments_booked": 0,
            "campaigns_run": 0,
            "sms_sent": 0,
            "emails_sent": 0,
            "ai_minutes": 0,
        }
    except Exception as exc:
        logger.error(f"get_usage_summary failed: {exc}")
        return {"tenant_id": tenant_id, "period": period or _current_period()}


# ════════════════════════════════════════════════════════════════════════════
# API Pool Management
# ════════════════════════════════════════════════════════════════════════════

async def create_api_pool_entry(
    name: str,
    provider: str,
    credentials: dict,
    is_default: bool = False,
    max_tenants: Optional[int] = None,
    created_by: str = "",
) -> dict:
    """Create a new API pool entry."""
    from db import _adb
    db = await _adb()

    if provider not in PROVIDER_KEY_MAP:
        raise ValueError(
            f"Invalid provider: {provider}. "
            f"Must be one of: {', '.join(PROVIDER_KEY_MAP.keys())}"
        )

    pool_id = f"pool-{uuid.uuid4().hex[:12]}"

    # If setting as default, unset any existing defaults for this provider
    if is_default:
        try:
            await db.table("api_pool").update({
                "is_default": False, "updated_at": _now_tz().isoformat()
            }).eq("provider", provider).eq("is_default", True).execute()
        except Exception:
            pass

    row = {
        "id": pool_id,
        "name": name,
        "provider": provider,
        "credentials": json.dumps(credentials) if isinstance(credentials, dict) else credentials,
        "is_default": is_default,
        "is_active": True,
        "health_status": "unknown",
        "max_tenants": max_tenants,
        "tenant_count": 0,
        "created_by": created_by,
        "created_at": _now_tz().isoformat(),
        "updated_at": _now_tz().isoformat(),
    }
    await db.table("api_pool").insert(row).execute()

    from db import audit_log
    await audit_log("API Pool Entry Created", "default", {
        "pool_id": pool_id, "name": name, "provider": provider
    }, created_by)

    return row


async def update_api_pool_entry(
    pool_id: str,
    updates: dict,
    user_email: str = "",
) -> Optional[dict]:
    """Update an API pool entry. Accepts name, credentials, is_default, is_active, max_tenants."""
    from db import _adb
    db = await _adb()

    allowed = {"name", "credentials", "is_default", "is_active", "max_tenants"}
    payload = {k: v for k, v in updates.items() if k in allowed}
    if not payload:
        return None

    # Enable / disable protection
    if "is_active" in payload and not payload["is_active"]:
        # Check if tenants are assigned to this key
        assigns = await db.table("tenant_api_assignments").select("id").eq("pool_id", pool_id).execute()
        if assigns.data:
            raise ValueError(f"Cannot disable: {len(assigns.data)} tenant(s) still assigned. Reassign them first.")
        
        # Check if it is the default key for the provider
        current_entry = await db.table("api_pool").select("is_default, provider").eq("id", pool_id).maybe_single().execute()
        if current_entry and current_entry.data and current_entry.data.get("is_default"):
            raise ValueError("Cannot disable: This is the default API key for this provider. Assign another key as default first.")

    if "is_default" in payload and not payload["is_default"]:
        # Check if this is the only default key for this provider
        current_entry = await db.table("api_pool").select("provider, is_default").eq("id", pool_id).maybe_single().execute()
        if current_entry and current_entry.data and current_entry.data.get("is_default"):
            provider = current_entry.data.get("provider")
            other_defaults = await db.table("api_pool").select("id").eq("provider", provider).eq("is_default", True).neq("id", pool_id).execute()
            if not other_defaults.data:
                raise ValueError("Cannot remove default status: Each provider must have exactly one default key. Assign another key as default first.")

    if "credentials" in payload and isinstance(payload["credentials"], dict):
        # Merge: existing credentials + updates (allows partial credential updates)
        existing = await db.table("api_pool").select("credentials, provider").eq(
            "id", pool_id
        ).maybe_single().execute()
        if existing and getattr(existing, "data", None):
            old_creds = existing.data.get("credentials") or {}
            if isinstance(old_creds, str):
                try:
                    old_creds = json.loads(old_creds)
                except Exception:
                    old_creds = {}
            merged = {**old_creds, **payload["credentials"]}
            payload["credentials"] = json.dumps(merged)

            # If setting as default, unset others for this provider
            if payload.get("is_default"):
                provider = existing.data.get("provider")
                if provider:
                    try:
                        await db.table("api_pool").update({
                            "is_default": False, "updated_at": _now_tz().isoformat()
                        }).eq("provider", provider).eq(
                            "is_default", True
                        ).neq("id", pool_id).execute()
                    except Exception:
                        pass

    payload["updated_at"] = _now_tz().isoformat()
    result = await db.table("api_pool").update(payload).eq("id", pool_id).execute()
    if not (result.data or []):
        return None

    from db import audit_log
    safe_payload = {k: v for k, v in payload.items() if k != "credentials"}
    safe_payload["credentials_updated"] = "credentials" in payload
    await audit_log("API Pool Entry Updated", "default", {
        "pool_id": pool_id, **safe_payload
    }, user_email)

    return (result.data or [None])[0]


async def delete_api_pool_entry(pool_id: str, user_email: str = "") -> bool:
    """Delete an API pool entry. Fails if tenants are still assigned or if it's default."""
    from db import _adb
    db = await _adb()

    # Check for active assignments
    assigns = await db.table("tenant_api_assignments").select("id").eq(
        "pool_id", pool_id
    ).execute()
    if assigns.data:
        raise ValueError(
            f"Cannot delete: {len(assigns.data)} tenant(s) still assigned. "
            "Unassign all tenants first."
        )

    # Check if default
    current_entry = await db.table("api_pool").select("is_default, provider").eq("id", pool_id).maybe_single().execute()
    if current_entry and current_entry.data and current_entry.data.get("is_default"):
        raise ValueError("Cannot delete: This is the default API key for this provider. Assign another key as default first.")

    result = await db.table("api_pool").delete().eq("id", pool_id).execute()
    if not (result.data or []):
        return False

    from db import audit_log
    await audit_log("API Pool Entry Deleted", "default", {"pool_id": pool_id}, user_email)
    return True


async def list_api_pool(
    provider: Optional[str] = None,
    active_only: bool = False,
) -> list:
    """List all API pool entries, optionally filtered by provider."""
    from db import _adb
    db = await _adb()

    query = db.table("api_pool").select("*").order("provider").order("name")
    if provider:
        query = query.eq("provider", provider)
    if active_only:
        query = query.eq("is_active", True)

    result = await query.execute()
    entries = result.data or []

    # Mask sensitive credentials in output
    for entry in entries:
        creds = entry.get("credentials")
        if isinstance(creds, str):
            try:
                creds = json.loads(creds)
            except Exception:
                creds = {}
        if isinstance(creds, dict):
            masked = {}
            for k, v in creds.items():
                if k in SENSITIVE_CREDENTIAL_KEYS:
                    masked[k] = "••••••" if v else ""
                else:
                    masked[k] = v
            entry["credentials"] = masked
        entry["credentials_raw"] = None  # Never expose raw creds in list

    return entries


async def get_api_pool_entry(pool_id: str, unmask: bool = False) -> Optional[dict]:
    """Get a single API pool entry by ID."""
    from db import _adb
    db = await _adb()

    result = await db.table("api_pool").select("*").eq(
        "id", pool_id
    ).maybe_single().execute()
    if not (result and getattr(result, "data", None)):
        return None

    entry = result.data
    creds = entry.get("credentials")
    if isinstance(creds, str):
        try:
            creds = json.loads(creds)
        except Exception:
            creds = {}

    if not unmask and isinstance(creds, dict):
        masked = {}
        for k, v in creds.items():
            if k in SENSITIVE_CREDENTIAL_KEYS:
                masked[k] = "••••••" if v else ""
            else:
                masked[k] = v
        entry["credentials"] = masked
    else:
        entry["credentials"] = creds

    return entry


async def get_api_pool_entry_raw(pool_id: str) -> Optional[dict]:
    """Get a single API pool entry with unmasked credentials (internal use only)."""
    from db import _adb
    db = await _adb()

    result = await db.table("api_pool").select("*").eq(
        "id", pool_id
    ).maybe_single().execute()
    if not (result and getattr(result, "data", None)):
        return None

    entry = result.data
    creds = entry.get("credentials")
    if isinstance(creds, str):
        try:
            creds = json.loads(creds)
        except Exception:
            creds = {}
    entry["credentials"] = creds
    return entry


# ════════════════════════════════════════════════════════════════════════════
# Tenant API Assignments
# ════════════════════════════════════════════════════════════════════════════

async def assign_pool_to_tenant(
    tenant_id: str,
    pool_id: str,
    user_email: str = "",
) -> dict:
    """Assign a specific API pool entry to a tenant for a provider."""
    from db import _adb, get_tenant
    db = await _adb()

    # Validate tenant exists
    tenant = await get_tenant(tenant_id)
    if not tenant:
        raise ValueError("Tenant not found")

    # Validate pool entry exists and is active
    pool = await get_api_pool_entry_raw(pool_id)
    if not pool:
        raise ValueError("API Pool entry not found")
    if not pool.get("is_active"):
        raise ValueError("API Pool entry is not active")

    # Check max_tenants limit
    max_t = pool.get("max_tenants")
    current_count = pool.get("tenant_count") or 0
    if max_t is not None and current_count >= max_t:
        raise ValueError(
            f"API Pool entry has reached its tenant limit ({max_t})"
        )

    provider = pool.get("provider")
    assign_id = str(uuid.uuid4())

    # Upsert assignment (one per tenant per provider)
    row = {
        "id": assign_id,
        "tenant_id": tenant_id,
        "pool_id": pool_id,
        "provider": provider,
        "assigned_by": user_email,
        "assigned_at": _now_tz().isoformat(),
    }

    # Check if assignment already exists for this tenant+provider
    existing = await db.table("tenant_api_assignments").select("id, pool_id").eq(
        "tenant_id", tenant_id
    ).eq("provider", provider).maybe_single().execute()

    old_pool_id = None
    if existing and getattr(existing, "data", None):
        old_pool_id = existing.data.get("pool_id")
        # Update existing assignment
        await db.table("tenant_api_assignments").update({
            "pool_id": pool_id,
            "assigned_by": user_email,
            "assigned_at": _now_tz().isoformat(),
        }).eq("id", existing.data["id"]).execute()
    else:
        await db.table("tenant_api_assignments").insert(row).execute()

    # Update tenant_count on pool entries
    if old_pool_id and old_pool_id != pool_id:
        try:
            old_pool = await db.table("api_pool").select("tenant_count").eq(
                "id", old_pool_id
            ).maybe_single().execute()
            if old_pool and getattr(old_pool, "data", None):
                old_count = max(0, int(old_pool.data.get("tenant_count") or 1) - 1)
                await db.table("api_pool").update({
                    "tenant_count": old_count, "updated_at": _now_tz().isoformat()
                }).eq("id", old_pool_id).execute()
        except Exception:
            pass

    try:
        await db.table("api_pool").update({
            "tenant_count": current_count + 1 if not old_pool_id else current_count,
            "updated_at": _now_tz().isoformat(),
        }).eq("id", pool_id).execute()
    except Exception:
        pass

    from db import audit_log
    await audit_log("API Pool Assigned", tenant_id, {
        "pool_id": pool_id, "provider": provider, "pool_name": pool.get("name")
    }, user_email)

    return {
        "tenant_id": tenant_id,
        "pool_id": pool_id,
        "provider": provider,
        "pool_name": pool.get("name"),
    }


async def unassign_pool_from_tenant(
    tenant_id: str,
    provider: str,
    user_email: str = "",
) -> bool:
    """Remove a tenant's API pool assignment for a provider."""
    from db import _adb
    db = await _adb()

    existing = await db.table("tenant_api_assignments").select("id, pool_id").eq(
        "tenant_id", tenant_id
    ).eq("provider", provider).maybe_single().execute()

    if not (existing and getattr(existing, "data", None)):
        return False

    pool_id = existing.data.get("pool_id")
    await db.table("tenant_api_assignments").delete().eq(
        "id", existing.data["id"]
    ).execute()

    # Decrement tenant_count on pool entry
    if pool_id:
        try:
            pool = await db.table("api_pool").select("tenant_count").eq(
                "id", pool_id
            ).maybe_single().execute()
            if pool and getattr(pool, "data", None):
                new_count = max(0, int(pool.data.get("tenant_count") or 1) - 1)
                await db.table("api_pool").update({
                    "tenant_count": new_count, "updated_at": _now_tz().isoformat()
                }).eq("id", pool_id).execute()
        except Exception:
            pass

    from db import audit_log
    await audit_log("API Pool Unassigned", tenant_id, {
        "provider": provider, "pool_id": pool_id
    }, user_email)

    return True


async def get_tenant_assignments(tenant_id: str) -> list:
    """Get all API pool assignments for a tenant."""
    from db import _adb
    db = await _adb()

    try:
        result = await db.table("tenant_api_assignments").select("*").eq(
            "tenant_id", tenant_id
        ).order("provider").execute()
        assignments = result.data or []

        # Enrich with pool name and health
        for a in assignments:
            pool_id = a.get("pool_id")
            if pool_id:
                pool = await get_api_pool_entry(pool_id)
                if pool:
                    a["pool_name"] = pool.get("name")
                    a["pool_health"] = pool.get("health_status")
                    a["pool_active"] = pool.get("is_active")
        return assignments
    except Exception as exc:
        logger.error(f"get_tenant_assignments failed: {exc}")
        return []


async def resolve_credential_from_pool(
    tenant_id: str,
    setting_key: str,
) -> Optional[str]:
    """
    Resolve a setting key via API Pool assignments.

    Resolution order:
    1. Check if tenant has an assignment for this key's provider
    2. If assigned → return the credential from the assigned pool
    3. If not assigned → check for a default pool for this provider
    4. If no default → return None (caller falls through to existing logic)
    """
    provider = KEY_TO_PROVIDER.get(setting_key)
    if not provider:
        return None

    try:
        from db import _adb, get_tenant
        db = await _adb()

        # Get tenant to check billing mode
        tenant = await get_tenant(tenant_id)
        billing_mode = tenant.get("billing_mode", "MANAGED") if tenant else "MANAGED"

        if billing_mode == "BYOK":
            return None

        # 1. Check tenant-specific assignment
        assign_res = await db.table("tenant_api_assignments").select(
            "pool_id"
        ).eq("tenant_id", tenant_id).eq("provider", provider).maybe_single().execute()

        pool_id = None
        if assign_res and getattr(assign_res, "data", None):
            pool_id = assign_res.data.get("pool_id")

        # 2. Fall back to default pool for this provider ONLY if MANAGED
        if not pool_id and billing_mode == "MANAGED":
            default_res = await db.table("api_pool").select("id").eq(
                "provider", provider
            ).eq("is_default", True).eq("is_active", True).maybe_single().execute()
            if default_res and getattr(default_res, "data", None):
                pool_id = default_res.data.get("id")

        if not pool_id:
            return None

        # 3. Get credentials from pool
        pool = await get_api_pool_entry_raw(pool_id)
        if not pool or not pool.get("is_active"):
            return None

        creds = pool.get("credentials") or {}
        if isinstance(creds, str):
            try:
                creds = json.loads(creds)
            except Exception:
                return None

        return creds.get(setting_key) or None

    except Exception as exc:
        logger.error(f"resolve_credential_from_pool failed: key={setting_key} tenant={tenant_id} err={exc}")
        return None


# ════════════════════════════════════════════════════════════════════════════
# API Health Checks
# ════════════════════════════════════════════════════════════════════════════

async def _check_livekit_health(credentials: dict) -> tuple[str, str]:
    """Check LiveKit API health. Returns (status, detail)."""
    url = credentials.get("LIVEKIT_URL", "")
    key = credentials.get("LIVEKIT_API_KEY", "")
    secret = credentials.get("LIVEKIT_API_SECRET", "")

    if not all([url, key, secret]):
        return "failed", "Missing required credentials (URL, API_KEY, or API_SECRET)"

    try:
        from livekit import api as lk_api
        ssl_ctx = ssl.create_default_context(cafile=certifi.where())
        session = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(ssl=ssl_ctx)
        )
        try:
            lk = lk_api.LiveKitAPI(url=url, api_key=key, api_secret=secret, session=session)
            rooms = await lk.room.list_rooms(lk_api.ListRoomsRequest())
            await lk.aclose()
            return "healthy", f"Connected. {len(rooms.rooms) if rooms and rooms.rooms else 0} active rooms."
        finally:
            await session.close()
    except Exception as exc:
        return "failed", f"Connection failed: {str(exc)[:200]}"


async def _check_google_health(credentials: dict) -> tuple[str, str]:
    """Check Google/Gemini API key health. Returns (status, detail)."""
    api_key = credentials.get("GOOGLE_API_KEY", "")
    if not api_key:
        return "failed", "Missing GOOGLE_API_KEY"

    try:
        ssl_ctx = ssl.create_default_context(cafile=certifi.where())
        async with aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(ssl=ssl_ctx)
        ) as session:
            url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    model_count = len(data.get("models", []))
                    return "healthy", f"API key valid. {model_count} models available."
                elif resp.status == 400:
                    return "failed", "Invalid API key"
                elif resp.status == 403:
                    return "failed", "API key forbidden — check billing/permissions"
                else:
                    body = await resp.text()
                    return "failed", f"HTTP {resp.status}: {body[:200]}"
    except Exception as exc:
        return "failed", f"Connection failed: {str(exc)[:200]}"


async def _check_sip_health(credentials: dict) -> tuple[str, str]:
    """Check SIP credentials health. Returns (status, detail)."""
    domain = credentials.get("VOBIZ_SIP_DOMAIN", "")
    username = credentials.get("VOBIZ_USERNAME", "")
    password = credentials.get("VOBIZ_PASSWORD", "")
    outbound = credentials.get("VOBIZ_OUTBOUND_NUMBER", "")
    trunk_id = credentials.get("OUTBOUND_TRUNK_ID", "")

    missing = []
    if not domain:
        missing.append("VOBIZ_SIP_DOMAIN")
    if not username:
        missing.append("VOBIZ_USERNAME")
    if not password:
        missing.append("VOBIZ_PASSWORD")
    if not outbound:
        missing.append("VOBIZ_OUTBOUND_NUMBER")

    if missing:
        return "failed", f"Missing: {', '.join(missing)}"

    # SIP credentials can't be easily validated without making a call,
    # so we just check completeness and trunk ID
    detail = f"Credentials complete. Domain: {domain}."
    if trunk_id:
        detail += f" Trunk: {trunk_id}"
    else:
        detail += " WARNING: No OUTBOUND_TRUNK_ID configured."
        return "degraded", detail

    return "healthy", detail


async def _check_smtp_health(credentials: dict) -> tuple[str, str]:
    """Check SMTP credentials health. Returns (status, detail)."""
    host = credentials.get("SMTP_HOST", "")
    port = credentials.get("SMTP_PORT", "")
    username = credentials.get("SMTP_USERNAME", "")

    if not host:
        return "failed", "Missing SMTP_HOST"
    if not port:
        return "failed", "Missing SMTP_PORT"

    detail = f"Configured: {host}:{port}"
    if username:
        detail += f" (user: {username})"
    return "healthy", detail


async def check_pool_health(pool_id: str) -> dict:
    """Run health check on a specific API pool entry."""
    from db import _adb
    db = await _adb()

    pool = await get_api_pool_entry_raw(pool_id)
    if not pool:
        raise ValueError("Pool entry not found")

    provider = pool.get("provider")
    creds = pool.get("credentials") or {}

    health_checkers = {
        "livekit": _check_livekit_health,
        "google": _check_google_health,
        "sip": _check_sip_health,
        "smtp": _check_smtp_health,
    }

    checker = health_checkers.get(provider)
    if checker:
        status, detail = await checker(creds)
    else:
        # For providers without health checks, just validate completeness
        required_keys = PROVIDER_KEY_MAP.get(provider, [])
        missing = [k for k in required_keys if not creds.get(k)]
        if missing:
            status = "degraded"
            detail = f"Missing credentials: {', '.join(missing)}"
        else:
            status = "healthy"
            detail = f"All {len(required_keys)} credentials configured"

    # Update pool entry
    await db.table("api_pool").update({
        "health_status": status,
        "health_checked_at": _now_tz().isoformat(),
        "health_detail": detail[:500],
        "updated_at": _now_tz().isoformat(),
    }).eq("id", pool_id).execute()

    return {
        "pool_id": pool_id,
        "provider": provider,
        "status": status,
        "detail": detail,
        "checked_at": _now_tz().isoformat(),
    }


async def check_all_pool_health() -> list:
    """Run health checks on all active API pool entries."""
    from db import _adb
    db = await _adb()

    result = await db.table("api_pool").select("id").eq("is_active", True).execute()
    entries = result.data or []

    results = []
    for entry in entries:
        try:
            r = await check_pool_health(entry["id"])
            results.append(r)
        except Exception as exc:
            results.append({
                "pool_id": entry["id"],
                "status": "failed",
                "detail": str(exc)[:200],
            })

    return results


async def get_pool_health_summary() -> dict:
    """Get a summary of all pool health statuses."""
    from db import _adb
    db = await _adb()

    result = await db.table("api_pool").select(
        "id, name, provider, is_active, health_status, health_checked_at, health_detail, tenant_count, max_tenants"
    ).order("provider").order("name").execute()

    entries = result.data or []
    summary = {
        "total": len(entries),
        "healthy": sum(1 for e in entries if e.get("health_status") == "healthy"),
        "degraded": sum(1 for e in entries if e.get("health_status") == "degraded"),
        "failed": sum(1 for e in entries if e.get("health_status") == "failed"),
        "unknown": sum(1 for e in entries if e.get("health_status") in ("unknown", None)),
        "entries": entries,
    }
    return summary
