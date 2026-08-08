import hashlib
import json
import secrets
from datetime import datetime, timedelta

from sqlalchemy.exc import IntegrityError

from .app import db
from .booking_workflow import create_booking
from .customer_service import normalize_phone, resolve_customer
from .models.models import (
    Salon, StaffMember, WaitingListEntry, WaitingListHistory,
    WaitingListOffer, WaitingListPreference,
)
from .opening_hours_service import ONLINE_BOOKING, fits_schedule
from .staff_availability import (
    choose_staff, select_resources, staff_service_duration,
    validate_staff_assignment,
)

ACTIVE_ENTRY_STATES = ("waiting", "offered")
ACTIVE_OFFER_STATES = ("pending",)
STATUS_LABELS={"waiting":"Em espera","offered":"Oferta enviada","accepted":"Aceite","declined":"Recusada","expired":"Expirada","cancelled":"Cancelada","completed":"Concluída","pending":"Oferta enviada"}


def waiting_status_label(value):
    return STATUS_LABELS.get(value,value)


def _preferences_overlap(existing, requested):
    if not existing or not requested: return True
    for old in existing:
        for new in requested:
            same_day=(old.preferred_date and new.get("preferred_date")==old.preferred_date) or (old.preferred_date is None and new.get("preferred_date") is None and old.weekday==new.get("weekday"))
            if not same_day: continue
            if old.any_time or new.get("any_time"): return True
            if old.start_time < new.get("end_time") and old.end_time > new.get("start_time"): return True
    return False


def renew_offer_token(offer):
    if offer.status != "pending" or offer.whatsapp_sent_at or offer.email_sent_at:
        return None
    raw_token = secrets.token_urlsafe(32)
    offer.token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    db.session.commit()
    return raw_token


def add_history(entry, event, *, administrator=None, details=None):
    item = WaitingListHistory(
        entry_id=entry.id,
        event=event,
        actor_admin_id=administrator.id if administrator else None,
        details_json=json.dumps(details, default=str, ensure_ascii=False) if details else None,
    )
    db.session.add(item)
    return item


def create_entry(*, salon, service, name, phone, email="", language="pt",
                 contact_consent=False, preferred_staff=None, any_salon=False,
                 notes="", priority=0, preferences=None, customer=None,
                 valid_until=None, contact_channel="whatsapp",
                 preference_mode="single_date", update_existing=False,
                 phone_country="PT"):
    if not contact_consent:
        raise ValueError("É necessário consentimento para receber ofertas.")
    phone = normalize_phone(phone, phone_country)
    if not phone:
        raise ValueError("Telefone inválido.")
    customer = customer or resolve_customer(name=name, phone=phone, email=email, language=language)
    candidates = WaitingListEntry.query.filter(
        WaitingListEntry.customer_id == customer.id,
        WaitingListEntry.salon_id == (salon.id if salon else None),
        WaitingListEntry.service_id == service.id,
        WaitingListEntry.status.in_(ACTIVE_ENTRY_STATES),
    ).order_by(WaitingListEntry.id).all()
    existing=next((item for item in candidates if _preferences_overlap(item.preferences,preferences or [])),None)
    if existing and update_existing:
        existing.client_name=name.strip(); existing.client_phone=phone
        existing.client_email=email.strip() or None; existing.language=language
        existing.contact_consent=True; existing.operational_consent_at=datetime.utcnow()
        existing.contact_channel=contact_channel; existing.preference_mode=preference_mode
        existing.valid_until=valid_until; existing.preferred_staff=preferred_staff
        existing.no_staff_preference=preferred_staff is None; existing.notes=notes.strip()
        existing.preferences.clear()
        for value in preferences or []: existing.preferences.append(WaitingListPreference(**value))
        add_history(existing,"preferences_updated",details={"source":"public_duplicate"})
        db.session.commit(); existing.was_updated=True
        return existing
    if existing:
        add_history(existing,"duplicate_detected",details={"source":"public"});db.session.commit()
        existing.was_duplicate=True
        return existing
    entry = WaitingListEntry(
        customer=customer, client_name=name.strip(), client_phone=phone,
        client_email=email.strip() or None, language=language,
        contact_consent=True, salon=salon, any_salon=any_salon,
        service=service, category=service.category,
        preferred_staff=preferred_staff,
        no_staff_preference=preferred_staff is None,
        notes=notes.strip(), priority=priority, status="waiting",
        operational_consent_at=datetime.utcnow(),contact_channel=contact_channel,
        preference_mode=preference_mode,valid_until=valid_until,
    )
    db.session.add(entry)
    db.session.flush()
    for value in preferences or []:
        entry.preferences.append(WaitingListPreference(**value))
    add_history(entry, "created")
    db.session.commit()
    return entry


def preference_matches(entry, start, duration):
    if not entry.preferences:
        return True
    end = (start + timedelta(minutes=duration)).time()
    for pref in entry.preferences:
        if pref.preferred_date and pref.preferred_date != start.date():
            continue
        if pref.weekday is not None and pref.weekday != start.weekday():
            continue
        if pref.any_time or (pref.start_time and pref.end_time and start.time() >= pref.start_time and end <= pref.end_time):
            return True
    return False


def compatible_staff(entry, salon, start):
    candidates = [entry.preferred_staff] if entry.preferred_staff_id else (
        StaffMember.query.filter_by(is_active=True).order_by(StaffMember.display_order, StaffMember.id).all()
    )
    for staff in candidates:
        if not staff:
            continue
        duration = staff_service_duration(staff, entry.service)
        if not fits_schedule(salon, start.date(), start.time(), duration, ONLINE_BOOKING):
            continue
        if preference_matches(entry, start, duration) and not validate_staff_assignment(
            staff, salon, entry.service, start,
            explicit_resource_ids=[entry.resource_id] if entry.resource_id else None,
        ):
            return staff
    return None


def ranked_entries(*, salon, service, start):
    query = WaitingListEntry.query.filter(
        WaitingListEntry.status.in_(ACTIVE_ENTRY_STATES),
        WaitingListEntry.contact_consent.is_(True),
        WaitingListEntry.service_id == service.id,
        db.or_(WaitingListEntry.valid_until.is_(None),WaitingListEntry.valid_until >= start.date()),
        db.or_(WaitingListEntry.salon_id == salon.id, WaitingListEntry.any_salon.is_(True)),
    )
    compatible = []
    for entry in query.all():
        staff = compatible_staff(entry, salon, start)
        if staff:
            recurring = 1 if entry.customer and entry.customer.total_bookings else 0
            compatible.append((entry, staff, recurring))
    compatible.sort(key=lambda item: (-item[0].priority, item[0].created_at, -item[2], item[0].id))
    return compatible


def create_offer(entry, *, salon, staff, start, ttl_minutes=30, administrator=None):
    if entry.status not in ACTIVE_ENTRY_STATES or not entry.contact_consent:
        return None, None
    expires = datetime.utcnow() + timedelta(minutes=ttl_minutes)
    slot_end = start + timedelta(minutes=staff_service_duration(staff, entry.service))
    if WaitingListOffer.query.filter_by(entry_id=entry.id, status="pending").first():
        add_history(entry, "offer_duplicate_ignored", administrator=administrator, details={"starts_at": start})
        db.session.commit()
        return None, None
    active = WaitingListOffer.query.filter(
        WaitingListOffer.status.in_(ACTIVE_OFFER_STATES),
        WaitingListOffer.salon_id == salon.id,
        WaitingListOffer.starts_at < slot_end,
    ).all()
    if any(start < offer.starts_at + timedelta(minutes=staff_service_duration(offer.staff_member, offer.entry.service)) for offer in active):
        return None, None
    if validate_staff_assignment(staff, salon, entry.service, start):
        return None, None
    raw_token = secrets.token_urlsafe(32)
    offer = WaitingListOffer(
        entry=entry, salon=salon, staff_member=staff, starts_at=start,
        expires_at=expires, token_hash=hashlib.sha256(raw_token.encode()).hexdigest(),
        status="pending",
    )
    entry.status = "offered"
    db.session.add(offer)
    db.session.flush()
    add_history(entry, "offered", administrator=administrator, details={
        "offer_id": offer.id, "starts_at": start, "ends_at": slot_end,
        "salon_id": salon.id, "staff_member_id": staff.id,
        "resource_ids": [entry.resource_id] if entry.resource_id else [],
        "selection_reason": "deterministic_priority_and_compatibility",
    })
    db.session.commit()
    return offer, raw_token


def expire_offers(now=None):
    now = now or datetime.utcnow()
    offers = WaitingListOffer.query.filter_by(status="pending").filter(WaitingListOffer.expires_at <= now).all()
    for offer in offers:
        offer.status = "expired"
        offer.token_hash = hashlib.sha256(secrets.token_bytes(32)).hexdigest()
        offer.responded_at = now
        offer.entry.status = "waiting"
        add_history(offer.entry, "expired", details={"offer_id": offer.id})
    db.session.commit()
    return len(offers)


def accept_offer(token):
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    offer = WaitingListOffer.query.filter_by(token_hash=token_hash).with_for_update().first()
    now = datetime.utcnow()
    if not offer or offer.status != "pending":
        raise ValueError("Oferta inválida ou já utilizada.")
    if offer.expires_at <= now:
        offer.status = "expired"
        offer.entry.status = "waiting"
        add_history(offer.entry, "expired", details={"offer_id": offer.id})
        db.session.commit()
        raise ValueError("A oferta expirou.")
    entry = offer.entry
    if validate_staff_assignment(offer.staff_member, offer.salon, entry.service, offer.starts_at):
        raise ValueError("A vaga já não está disponível.")
    creation = create_booking(
        salon=offer.salon, service=entry.service, customer=entry.customer,
        client_name=entry.client_name, client_phone=entry.client_phone,
        client_email=entry.client_email or "", language=entry.language,
        appointment_date=offer.starts_at.date(), appointment_time=offer.starts_at.time(),
        notes=entry.notes or "", staff_member=offer.staff_member,
        resource_ids=[entry.resource_id] if entry.resource_id else None,
    )
    creation.booking.public_booking_token = creation.cancellation_token
    offer.status = "accepted"
    offer.responded_at = now
    offer.booking = creation.booking
    entry.status = "completed"
    add_history(entry, "accepted", details={"offer_id": offer.id, "booking_id": creation.booking.id})
    db.session.commit()
    return creation.booking


def offer_next_for_slot(*, salon, service, start, ttl_minutes=30, administrator=None):
    expire_offers()
    for entry, staff, _ in ranked_entries(salon=salon, service=service, start=start):
        offer, token = create_offer(entry, salon=salon, staff=staff, start=start, ttl_minutes=ttl_minutes, administrator=administrator)
        if offer:
            return offer, token
    return None, None


def notification_payload(offer, channel):
    if channel not in ("whatsapp", "email"):
        raise ValueError("Canal inválido.")
    return {
        "channel": channel,
        "template": "waiting_list_slot_available",
        "recipient": offer.entry.client_phone if channel == "whatsapp" else offer.entry.client_email,
        "language": offer.entry.language,
        "context": {"service": offer.entry.service.name(offer.entry.language), "starts_at": offer.starts_at.isoformat()},
        "automatic_send": False,
    }
