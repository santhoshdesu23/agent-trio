"""Service layer for EventVendor CRUD, budget integration, and same-category comparison."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from pymongo import DESCENDING
from pymongo.errors import DuplicateKeyError

from app.db.mongo import get_mongo_db
from app.models.ai import EventPlan
from app.models.event import Event
from app.models.vendor import EventVendor
from app.schemas.vendor import (
    VendorCreateInput,
    VendorQuotationInput,
    VendorStatusInput,
    VendorUpdateInput,
)
from app.services.event_service import get_user_event


class VendorError(Exception):
    """Base vendor domain exception."""


class VendorNotFoundError(VendorError):
    """Raised when a vendor does not exist or does not belong to the owned event."""


class DuplicateVendorError(VendorError):
    """Raised when a vendor with the same name and category already exists for the event."""


def _parse_vendor_uuid(vendor_id: str | uuid.UUID) -> uuid.UUID:
    if isinstance(vendor_id, uuid.UUID):
        return vendor_id
    try:
        return uuid.UUID(str(vendor_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise VendorNotFoundError("Vendor was not found.") from exc


def list_event_vendors(
    event_id: str | uuid.UUID,
    user_id: uuid.UUID,
    *,
    category: str | None = None,
) -> list[EventVendor]:
    """Return all vendors belonging to an owned event."""
    event = get_user_event(str(event_id), user_id)
    cursor = get_mongo_db()["event_vendors"].find({"event_id": str(event.id)}).sort(
        "created_at", DESCENDING
    )
    vendors = [EventVendor.from_doc(doc) for doc in cursor]
    if category and category.strip():
        target = category.strip().lower()
        vendors = [v for v in vendors if v.category.strip().lower() == target]
    return vendors


def get_event_vendor(
    event_id: str | uuid.UUID,
    vendor_id: str | uuid.UUID,
    user_id: uuid.UUID,
) -> EventVendor:
    """Fetch a single vendor strictly scoped to an owned event."""
    event = get_user_event(str(event_id), user_id)
    parsed_vendor_id = _parse_vendor_uuid(vendor_id)
    doc = get_mongo_db()["event_vendors"].find_one(
        {"id": str(parsed_vendor_id), "event_id": str(event.id)}
    )
    if doc is None:
        raise VendorNotFoundError("Vendor was not found.")
    return EventVendor.from_doc(doc)


def create_event_vendor(
    event_id: str | uuid.UUID,
    user_id: uuid.UUID,
    payload: VendorCreateInput,
) -> EventVendor:
    """Create a vendor scoped to an owned event."""
    event = get_user_event(str(event_id), user_id)
    vendor = EventVendor(
        event_id=event.id,
        created_by_user_id=user_id,
        name=payload.name,
        category=payload.category,
        contact_person=payload.contact_person,
        email=str(payload.email) if payload.email else None,
        phone=payload.phone,
        quoted_price=payload.quoted_price,
        currency=payload.currency or event.currency,
        budget_category=payload.budget_category,
        booking_status=payload.booking_status,
        notes=payload.notes,
    )
    try:
        get_mongo_db()["event_vendors"].insert_one(vendor.to_doc())
    except DuplicateKeyError as exc:
        raise DuplicateVendorError(
            "A vendor with this name and category already exists for this event."
        ) from exc
    return vendor


def update_event_vendor(
    event_id: str | uuid.UUID,
    vendor_id: str | uuid.UUID,
    user_id: uuid.UUID,
    payload: VendorUpdateInput,
) -> EventVendor:
    """Update vendor details inside a MongoDB atomic update."""
    vendor = get_event_vendor(event_id, vendor_id, user_id)
    raw = payload.model_dump(exclude_unset=True)

    if "name" in raw and payload.name is not None:
        vendor.name = payload.name
    if "category" in raw and payload.category is not None:
        vendor.category = payload.category
    if "contact_person" in raw:
        vendor.contact_person = payload.contact_person
    if "email" in raw:
        vendor.email = str(payload.email) if payload.email else None
    if "phone" in raw:
        vendor.phone = payload.phone
    if payload.clear_quoted_price:
        vendor.quoted_price = None
    elif "quoted_price" in raw:
        vendor.quoted_price = payload.quoted_price
    if "currency" in raw and payload.currency is not None:
        vendor.currency = payload.currency
    if "budget_category" in raw:
        vendor.budget_category = payload.budget_category
    if "booking_status" in raw and payload.booking_status is not None:
        vendor.booking_status = payload.booking_status
    if "notes" in raw and payload.notes is not None:
        vendor.notes = payload.notes

    vendor.updated_at = datetime.now(timezone.utc)
    get_mongo_db()["event_vendors"].update_one(
        {"id": str(vendor.id), "event_id": str(vendor.event_id)},
        {"$set": vendor.to_doc()},
    )
    return vendor


def update_vendor_quotation(
    event_id: str | uuid.UUID,
    vendor_id: str | uuid.UUID,
    user_id: uuid.UUID,
    payload: VendorQuotationInput,
) -> EventVendor:
    """Update a vendor's quotation price/currency/budget_category."""
    vendor = get_event_vendor(event_id, vendor_id, user_id)
    if payload.clear_quoted_price:
        vendor.quoted_price = None
    elif payload.quoted_price is not None:
        vendor.quoted_price = payload.quoted_price
    if payload.currency is not None:
        vendor.currency = payload.currency
    if payload.budget_category is not None:
        vendor.budget_category = payload.budget_category
    if vendor.quoted_price is not None and vendor.booking_status in ("not_contacted", "contacted"):
        vendor.booking_status = "quotation_received"
    vendor.updated_at = datetime.now(timezone.utc)
    get_mongo_db()["event_vendors"].update_one(
        {"id": str(vendor.id), "event_id": str(vendor.event_id)},
        {"$set": vendor.to_doc()},
    )
    return vendor


def update_vendor_status(
    event_id: str | uuid.UUID,
    vendor_id: str | uuid.UUID,
    user_id: uuid.UUID,
    payload: VendorStatusInput,
) -> EventVendor:
    """Update a vendor's booking status without modifying budget actual_amount."""
    vendor = get_event_vendor(event_id, vendor_id, user_id)
    vendor.booking_status = payload.booking_status
    vendor.updated_at = datetime.now(timezone.utc)
    get_mongo_db()["event_vendors"].update_one(
        {"id": str(vendor.id), "event_id": str(vendor.event_id)},
        {"$set": {"booking_status": vendor.booking_status, "updated_at": vendor.updated_at}},
    )
    return vendor


def delete_event_vendor(
    event_id: str | uuid.UUID,
    vendor_id: str | uuid.UUID,
    user_id: uuid.UUID,
) -> None:
    """Delete an owned vendor."""
    vendor = get_event_vendor(event_id, vendor_id, user_id)
    get_mongo_db()["event_vendors"].delete_one(
        {"id": str(vendor.id), "event_id": str(vendor.event_id)}
    )


def compute_vendor_budget_summary(
    event: Event,
    vendors: list[EventVendor | dict[str, Any]],
    plan: EventPlan | dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare vendor commitments & quotations against event/plan budget using Decimal.

    Never double-counts quotations with actual expenses, never converts currencies
    without a verified rate, and never marks budget expenses paid on confirmation.
    """
    event_currency = str(event.currency or "USD").upper()
    confirmed_total = Decimal("0.00")
    quoted_total = Decimal("0.00")
    other_currency_totals: dict[str, dict[str, Decimal]] = defaultdict(
        lambda: {"confirmed": Decimal("0.00"), "quoted": Decimal("0.00")}
    )

    quoted_by_budget_cat: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    confirmed_by_budget_cat: dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    cats_with_quotes: set[str] = set()

    for v in vendors:
        status = v["booking_status"] if isinstance(v, dict) else v.booking_status
        if status == "cancelled":
            continue
        raw_price = v["quoted_price"] if isinstance(v, dict) else v.quoted_price
        curr = str((v["currency"] if isinstance(v, dict) else v.currency) or event_currency).upper()
        b_cat = (v["budget_category"] if isinstance(v, dict) else v.budget_category) or (
            v["category"] if isinstance(v, dict) else v.category
        )
        b_cat_key = str(b_cat or "").strip().lower()

        if raw_price is None or str(raw_price).strip() == "":
            continue
        price = Decimal(str(raw_price)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        if b_cat_key:
            cats_with_quotes.add(b_cat_key)

        if curr != event_currency:
            if status == "confirmed":
                other_currency_totals[curr]["confirmed"] += price
            elif status == "quotation_received":
                other_currency_totals[curr]["quoted"] += price
            continue

        if status == "confirmed":
            confirmed_total = (confirmed_total + price).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if b_cat_key:
                confirmed_by_budget_cat[b_cat_key] += price
        elif status == "quotation_received":
            quoted_total = (quoted_total + price).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if b_cat_key:
                quoted_by_budget_cat[b_cat_key] += price

    budget_items: list[dict[str, Any]] = []
    if plan is not None:
        budget_items = list(
            plan.get("budget_items", []) if isinstance(plan, dict) else (plan.budget_items or [])
        )

    categories_without_quotation: list[str] = []
    overspent_categories: list[dict[str, Any]] = []
    for item in budget_items:
        cat_name = str(item.get("category") or "").strip()
        cat_key = cat_name.lower()
        est = Decimal(str(item.get("estimated_amount", 0))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if cat_key and cat_key not in cats_with_quotes:
            categories_without_quotation.append(cat_name)
        cat_committed = confirmed_by_budget_cat.get(cat_key, Decimal("0.00"))
        cat_quoted = quoted_by_budget_cat.get(cat_key, Decimal("0.00"))
        cat_exposure = (cat_committed + cat_quoted).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if est > Decimal("0.00") and cat_exposure > est:
            overspent_categories.append(
                {
                    "category": cat_name,
                    "estimated_amount": f"{est:.2f}",
                    "vendor_exposure": f"{cat_exposure:.2f}",
                    "confirmed_amount": f"{cat_committed:.2f}",
                    "quoted_amount": f"{cat_quoted:.2f}",
                    "currency": event_currency,
                }
            )

    event_budget = Decimal(str(event.budget_total)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {
        "currency": event_currency,
        "event_budget": f"{event_budget:.2f}",
        "confirmed_commitments_total": f"{confirmed_total:.2f}",
        "pending_quotations_total": f"{quoted_total:.2f}",
        "exceeds_event_budget": confirmed_total > event_budget,
        "categories_without_quotation": categories_without_quotation,
        "overspent_categories": overspent_categories,
        "other_currencies": [
            {
                "currency": code,
                "confirmed_commitments_total": f"{vals['confirmed']:.2f}",
                "pending_quotations_total": f"{vals['quoted']:.2f}",
            }
            for code, vals in sorted(other_currency_totals.items())
        ],
    }


def group_vendors_for_comparison(
    vendors: list[EventVendor | dict[str, Any]],
) -> list[dict[str, Any]]:
    """Group non-cancelled vendors by category for side-by-side comparison.

    Never compares amounts across different currencies.
    """
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    display_names: dict[str, str] = {}

    for v in vendors:
        d = v if isinstance(v, dict) else v.to_dict()
        if d.get("booking_status") == "cancelled":
            continue
        raw_cat = str(d.get("category") or "Other").strip()
        key = raw_cat.lower()
        display_names.setdefault(key, raw_cat)
        grouped[key].append(d)

    comparisons: list[dict[str, Any]] = []
    for key, items in grouped.items():
        currencies = {str(i.get("currency") or "USD").upper() for i in items if i.get("quoted_price") is not None}
        comparisons.append(
            {
                "category": display_names[key],
                "vendor_count": len(items),
                "has_mixed_currencies": len(currencies) > 1,
                "currencies": sorted(currencies),
                "vendors": items,
            }
        )
    return sorted(comparisons, key=lambda c: c["category"].lower())


def extract_vendor_quote(
    event_id: str | uuid.UUID,
    user_id: uuid.UUID,
    *,
    quote_text: str,
    source_filename: str = "pasted_quote.txt",
) -> dict[str, Any]:
    """Use AI to extract structured vendor quote details (never auto-saved or auto-verified)."""
    event = get_user_event(str(event_id), user_id)
    from flask import current_app
    from app.schemas.vendor import VendorQuoteExtractionOutput
    from app.services.ai_orchestrator import build_ai_router_from_config

    router = build_ai_router_from_config(current_app.config)
    system_prompt = (
        "Extract structured vendor quotation fields from the provided text. "
        "Never invent pricing, terms, or inclusions that are not present. "
        "Return strict JSON matching the schema."
    )
    result = router.generate_structured(
        api_key="",
        api_key_slot="GROQ_API_KEY_1",
        schema_name="vendor_quote_extraction",
        response_schema=VendorQuoteExtractionOutput,
        system_prompt=system_prompt,
        user_payload={
            "event_currency": event.currency,
            "source_filename": source_filename,
            "quote_text": quote_text[:20000],
        },
        max_completion_tokens=1400,
        temperature=0.1,
    )
    extracted = result.parsed.model_dump(mode="json")
    extracted["quote_source_ref"] = source_filename
    extracted["quote_verified"] = False
    return extracted


def record_vendor_decision(
    event_id: str | uuid.UUID,
    vendor_id: str | uuid.UUID,
    user_id: uuid.UUID,
    *,
    action: str,
    note: str = "",
) -> EventVendor:
    """Record an organizer decision (accept, reject, verify_quote) in vendor decision_history."""
    vendor = get_event_vendor(event_id, vendor_id, user_id)
    now = datetime.now(timezone.utc)
    if action == "accept":
        vendor.booking_status = "confirmed"
    elif action == "reject":
        vendor.booking_status = "cancelled"
    elif action == "verify_quote":
        vendor.quote_verified = True
    else:
        raise ValueError(f"Unsupported vendor decision action '{action}'.")

    history = list(vendor.decision_history or [])
    history.append(
        {
            "action": action,
            "note": note,
            "decided_by_user_id": str(user_id),
            "decided_at": now.isoformat(),
        }
    )
    vendor.decision_history = history
    vendor.updated_at = now
    get_mongo_db()["event_vendors"].update_one(
        {"id": str(vendor.id), "event_id": str(vendor.event_id)},
        {
            "$set": {
                "booking_status": vendor.booking_status,
                "quote_verified": vendor.quote_verified,
                "decision_history": vendor.decision_history,
                "updated_at": vendor.updated_at,
            }
        },
    )
    return vendor

