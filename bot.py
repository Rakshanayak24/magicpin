"""Vera, a privacy-first merchant engagement service.

The composer is deliberately deterministic: it turns the facts supplied by the
judge into a short, category-aware WhatsApp message without sending merchant or
customer data to an external service.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(title="Vera Contextual Engagement", version="1.0.0")
STARTED = time.time()
CONTEXTS: dict[tuple[str, str], dict[str, Any]] = {}
CONVERSATIONS: dict[str, dict[str, Any]] = {}
SENT: set[tuple[str, str]] = set()  # (trigger id, suppression key)
VALID_SCOPES = {"category", "merchant", "customer", "trigger"}


class ContextPush(BaseModel):
    scope: str
    context_id: str
    version: int = Field(ge=1)
    payload: dict[str, Any]
    delivered_at: str = ""


class Tick(BaseModel):
    now: str
    available_triggers: list[str] = []


class Reply(BaseModel):
    conversation_id: str
    merchant_id: str | None = None
    customer_id: str | None = None
    from_role: str
    message: str
    received_at: str = ""
    turn_number: int = 1


def get(scope: str, context_id: str | None) -> dict[str, Any] | None:
    return CONTEXTS.get((scope, context_id or ""), {}).get("payload")


def pct(value: Any) -> str:
    try:
        return f"{abs(float(value)) * 100:g}%"
    except (TypeError, ValueError):
        return ""


def active_offer(merchant: dict) -> str | None:
    return next((o.get("title") for o in merchant.get("offers", []) if o.get("status") == "active"), None)


def digest_item(category: dict, payload: dict) -> dict:
    wanted = payload.get("top_item_id") or payload.get("digest_item_id") or payload.get("alert_id")
    items = category.get("digest", [])
    return next((x for x in items if x.get("id") == wanted), payload.get("top_item", {}) or (items[0] if items else {}))


def hi(merchant: dict, customer: dict | None = None) -> bool:
    langs = (customer or {}).get("identity", {}).get("language_pref", "")
    return "hi" in str(langs).lower() or "hi" in merchant.get("identity", {}).get("languages", [])


def clean(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def compose(category: dict, merchant: dict, trigger: dict, customer: dict | None = None) -> dict[str, Any]:
    """Compose a single fact-grounded message for any newly injected context."""
    identity, payload = merchant.get("identity", {}), trigger.get("payload", {})
    name = identity.get("owner_first_name") or identity.get("name", "there")
    business = identity.get("name", "your business")
    kind = trigger.get("kind", "update")
    hindi = hi(merchant, customer)
    greeting = "Namaste" if hindi else "Hi"
    offer = active_offer(merchant)
    customer_name = (customer or {}).get("identity", {}).get("name", "there")
    send_as = "merchant_on_behalf" if customer else "vera"
    cta, body, rationale = "open_ended", "", ""

    if customer:
        # Consent is a hard guardrail for customer outreach.
        consent = customer.get("consent", {}).get("scope", [])
        if not consent or not customer.get("preferences", {}).get("reminder_opt_in", True):
            return {"body": "", "cta": "none", "send_as": send_as,
                    "suppression_key": trigger.get("suppression_key", ""),
                    "rationale": "No usable customer outreach consent; intentionally suppressed."}
        if kind in {"recall_due", "customer_lapsed_soft"}:
            due, slots = payload.get("due_date", ""), payload.get("available_slots", [])
            slot = slots[0].get("label") if slots else None
            suffix = f" I can reserve {slot}; reply YES." if slot else " Reply YES and we’ll help with a slot."
            body = f"{greeting} {customer_name} — {business} here. Your {payload.get('service_due', 'follow-up').replace('_', ' ')} is due {('by ' + due) if due else 'now'}." + suffix
            cta, rationale = "YES/STOP", "Consent-backed recall using the due service and an available slot when supplied."
        elif kind in {"appointment_tomorrow", "trial_followup", "wedding_package_followup"}:
            options = payload.get("next_session_options", [])
            slot = options[0].get("label") if options else payload.get("appointment_time", "")
            body = f"{greeting} {customer_name} — {business} here. Quick follow-up on your {kind.replace('_', ' ')}{(': ' + slot) if slot else ''}. Reply YES to confirm or STOP to opt out."
            cta, rationale = "YES/STOP", "Timely, consent-backed service follow-up without inventing an offer."
        elif kind == "chronic_refill_due":
            meds = ", ".join(payload.get("molecule_list", []))
            end = payload.get("stock_runs_out_iso", "")[:10]
            body = f"{greeting} {customer_name} — {business} here. Your refill for {meds} may run out by {end}. Reply YES if you’d like us to check availability and delivery."
            cta, rationale = "YES/STOP", "Safety-conscious refill reminder anchored to the supplied refill timing."
        else:
            body = f"{greeting} {customer_name} — {business} here. We have a follow-up related to your recent visit. Reply YES if you’d like help, or STOP to opt out."
            cta, rationale = "YES/STOP", "Consent-backed customer follow-up; context did not support a more specific claim."
    elif kind in {"research_digest", "regulation_change", "cde_opportunity"}:
        item = digest_item(category, payload)
        title, source = clean(item.get("title")), clean(item.get("source"))
        deadline = payload.get("deadline_iso", "")
        detail = f" {source}." if source else ""
        if kind == "regulation_change":
            body = f"{greeting} {name} — compliance heads-up for {business}: {title or 'a new category update'}{detail} {('Deadline: ' + deadline + '. ') if deadline else ''}Want the 3-point checklist?"
        elif kind == "cde_opportunity":
            body = f"{greeting} {name} — {title or 'a CDE opportunity'} is available{detail} {payload.get('credits', '')} credits{(', ' + str(payload.get('fee'))) if payload.get('fee') else ''}. Want the registration summary?"
        else:
            cohort = merchant.get("customer_aggregate", {}).get("high_risk_adult_count")
            relevance = f" You have {cohort} high-risk adults on record." if cohort else ""
            body = f"{greeting} {name} — {title or 'this week’s category update'}{detail}{relevance} Want a patient-friendly WhatsApp draft based on it?"
        rationale = "Category research/compliance item is cited and tied to the merchant’s actual cohort where available."
    elif kind in {"perf_dip", "perf_spike"}:
        metric, delta = payload.get("metric", "performance"), pct(payload.get("delta_pct"))
        baseline = payload.get("vs_baseline")
        direction = "up" if kind == "perf_spike" else "down"
        body = f"{greeting} {name} — {business}'s {metric} are {delta} {direction} over {payload.get('window', 'the recent period')}" + (f" (baseline {baseline})" if baseline is not None else "") + ". "
        body += "Want me to turn the likely driver into a ready-to-post update?" if kind == "perf_spike" else f"Your current listing has {merchant.get('performance', {}).get('views', 0):,} views; want the fastest fix I found?"
        rationale = "Performance change is stated with its supplied metric, delta, window, and merchant baseline."
    elif kind in {"renewal_due", "trial_followup", "winback_eligible"}:
        days = payload.get("days_remaining", merchant.get("subscription", {}).get("days_remaining"))
        amount = payload.get("renewal_amount")
        body = f"{greeting} {name} — your {payload.get('plan', merchant.get('subscription', {}).get('plan', ''))} access for {business} has {days} days remaining" if days is not None else f"{greeting} {name} — {business}'s plan expired {payload.get('days_since_expiry', '')} days ago"
        body += f" (₹{amount:,} to renew)" if isinstance(amount, int) else ""
        body += ". Want me to show the exact renewal options?"
        cta, rationale = "YES/STOP", "Clear plan timing and amount, followed by one low-friction renewal action."
    elif kind == "competitor_opened":
        body = f"{greeting} {name} — {payload.get('competitor_name', 'a new competitor')} opened {payload.get('distance_km', '')} km from {business} with {payload.get('their_offer', 'a local offer')}."
        body += f" Your active {offer} can be positioned differently; want a 2-line Google Post draft?" if offer else " Want a 2-line Google Post draft to protect local searches?"
        rationale = "Specific nearby-competition alert paired with a concrete, low-effort defensive action."
    elif kind in {"festival_upcoming", "ipl_match_today", "category_seasonal", "curious_ask_due"}:
        if kind == "ipl_match_today":
            hook = f"{payload.get('match')} is at {payload.get('venue')} today at {payload.get('match_time_iso', '')[11:16]}"
        elif kind == "festival_upcoming":
            hook = f"{payload.get('festival')} is on {payload.get('date')} ({payload.get('days_until')} days away)"
        elif kind == "category_seasonal":
            hook = f"{payload.get('season', 'seasonal')} demand signals: {', '.join(payload.get('trends', [])[:3])}"
        else:
            hook = "what service customers are asking for most this week"
        body = f"{greeting} {name} — quick local-growth idea for {business}: {hook}." + (f" Your {offer} is ready to feature." if offer else "") + " Want me to draft the post?"
        rationale = "Time-specific local/seasonal hook with a draft as the single next step."
    elif kind in {"review_theme_emerged", "gbp_unverified", "supply_alert", "active_planning_intent", "dormant_with_vera"}:
        if kind == "review_theme_emerged":
            body = f"{greeting} {name} — {payload.get('occurrences_30d')} recent reviews mention “{payload.get('theme', '').replace('_', ' ')}” and the trend is {payload.get('trend', 'new')}. Want a public reply + operational fix draft?"
        elif kind == "gbp_unverified":
            body = f"{greeting} {name} — {business}'s Google profile is still unverified. The available {payload.get('verification_path', 'verification')} route could lift discovery by an estimated {pct(payload.get('estimated_uplift_pct'))}. Want the exact steps?"
        elif kind == "supply_alert":
            body = f"{greeting} {name} — urgent stock alert: {payload.get('molecule')} batches {', '.join(payload.get('affected_batches', []))} from {payload.get('manufacturer')} are affected. Want the safe customer-contact checklist?"
        elif kind == "active_planning_intent":
            body = f"{greeting} {name} — picking up your plan for {payload.get('intent_topic', '').replace('_', ' ')}. I can draft the program outline and a launch post now. Reply YES to proceed."
            cta = "YES/STOP"
        else:
            body = f"{greeting} {name} — it’s been {payload.get('days_since_last_merchant_message', '')} days since we last spoke about {payload.get('last_topic', 'your profile')}. I found one concrete next step for {business}; want it?"
        rationale = "Uses the precise operational trigger and offers one useful next action."
    else:
        body = f"{greeting} {name} — there’s a new {kind.replace('_', ' ')} update for {business}. Want the concise action plan?"
        rationale = "New trigger acknowledged conservatively because its payload contained no usable facts."
    return {"body": body, "cta": cta, "send_as": send_as,
            "suppression_key": trigger.get("suppression_key", f"{kind}:{merchant.get('merchant_id', '')}"), "rationale": rationale}


def reply_action(message: str, state: dict[str, Any]) -> dict[str, Any]:
    text = clean(message).lower()
    auto = ["thank you for contacting", "our team will respond", "automated assistant", "team tak", "jaankari ke liye"]
    stop = ["stop", "don't message", "do not message", "spam", "not interested", "unsubscribe", "useless"]
    positive = ["yes", "ok", "okay", "let's do", "lets do", "proceed", "send", "next", "sure", "haan", "ha"]
    if any(x in text for x in stop):
        return {"action": "end", "rationale": "Merchant opted out or expressed dissatisfaction; ending immediately."}
    if any(x in text for x in auto):
        state["auto_replies"] = state.get("auto_replies", 0) + 1
        if state["auto_replies"] >= 2:
            return {"action": "end", "rationale": "Repeated WhatsApp Business auto-reply detected; avoiding futile follow-ups."}
        return {"action": "wait", "wait_seconds": 3600, "rationale": "Likely WhatsApp Business auto-reply; waiting for an owner response rather than consuming turns."}
    if any(x in text for x in positive):
        return {"action": "send", "body": "Done — I’m preparing the draft/checklist now. Reply with any detail you want included; otherwise I’ll keep it concise and ready to review.", "cta": "open_ended", "rationale": "Merchant committed, so the conversation switches directly to action mode."}
    if any(x in text for x in ["later", "busy", "wait"]):
        return {"action": "wait", "wait_seconds": 1800, "rationale": "Merchant asked for time; backing off for 30 minutes."}
    return {"action": "send", "body": "I can help with that. Share the one detail that matters most, and I’ll turn it into a ready-to-review draft.", "cta": "open_ended", "rationale": "Acknowledged the question and kept the next step focused."}


@app.get("/v1/healthz")
async def healthz():
    counts = {s: sum(1 for (scope, _) in CONTEXTS if scope == s) for s in VALID_SCOPES}
    return {"status": "ok", "uptime_seconds": int(time.time() - STARTED), "contexts_loaded": counts}


@app.get("/v1/metadata")
async def metadata():
    return {"team_name": "Context First", "team_members": ["Raksha"], "model": "deterministic-contextual-composer", "approach": "privacy-first rules + category retrieval + stateful reply safety", "contact_email": "not-provided", "version": "1.0.0", "submitted_at": datetime.now(timezone.utc).isoformat()}


@app.post("/v1/context")
async def push_context(body: ContextPush):
    if body.scope not in VALID_SCOPES:
        raise HTTPException(400, detail="invalid_scope")
    key, current = (body.scope, body.context_id), CONTEXTS.get((body.scope, body.context_id))
    if current and current["version"] >= body.version:
        return {"accepted": False, "reason": "stale_version", "current_version": current["version"]}
    CONTEXTS[key] = {"version": body.version, "payload": body.payload}
    return {"accepted": True, "ack_id": f"ack_{body.context_id}_v{body.version}", "stored_at": datetime.now(timezone.utc).isoformat()}


@app.post("/v1/tick")
async def tick(body: Tick):
    actions = []
    for trigger_id in body.available_triggers[:20]:
        trigger = get("trigger", trigger_id)
        if not trigger: continue
        dedup = (trigger_id, trigger.get("suppression_key", ""))
        if dedup in SENT: continue
        merchant = get("merchant", trigger.get("merchant_id"))
        if not merchant: continue
        category = get("category", merchant.get("category_slug"))
        customer = get("customer", trigger.get("customer_id")) if trigger.get("scope") == "customer" else None
        if not category or (trigger.get("scope") == "customer" and not customer): continue
        composed = compose(category, merchant, trigger, customer)
        if not composed["body"]: continue
        conversation_id = f"conv_{trigger_id}_{len(CONVERSATIONS) + 1}"
        CONVERSATIONS[conversation_id] = {"trigger_id": trigger_id, "auto_replies": 0}
        SENT.add(dedup)
        actions.append({"conversation_id": conversation_id, "merchant_id": trigger.get("merchant_id"), "customer_id": trigger.get("customer_id"), "trigger_id": trigger_id, "template_name": "vera_contextual_v1", "template_params": [merchant.get("identity", {}).get("name", ""), trigger.get("kind", "")], **composed})
    return {"actions": actions}


@app.post("/v1/reply")
async def reply(body: Reply):
    state = CONVERSATIONS.setdefault(body.conversation_id, {"auto_replies": 0})
    state.setdefault("turns", []).append({"from": body.from_role, "message": body.message})
    return reply_action(body.message, state)


@app.post("/v1/teardown")
async def teardown():
    CONTEXTS.clear(); CONVERSATIONS.clear(); SENT.clear()
    return {"cleared": True}
