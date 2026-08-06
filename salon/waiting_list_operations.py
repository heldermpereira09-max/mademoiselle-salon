from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from flask import current_app

from .app import db
from .models.models import AdminAuditLog, Salon, Service, WaitingListEntry, WaitingListOffer
from .opening_hours_service import ONLINE_BOOKING, get_schedule_windows
from .staff_availability import staff_service_duration
from .waiting_list_service import create_offer, expire_offers, ranked_entries, renew_offer_token
from .waiting_list_notifications import notify_waiting_list_offer
from .waiting_list_expiry import notify_expired_entry


@dataclass(frozen=True)
class ReleasedSlot:
    salon: Salon
    starts_at: datetime
    ends_at: datetime
    service: Service
    staff: object = None
    resource_ids: tuple = ()
    origin: str = "manual"
    event_reference: str = ""


def _audit(action, *, result="success", slot=None, details=None):
    payload = dict(details or {})
    if slot:
        payload.update({"origin": slot.origin, "event_reference": slot.event_reference,
            "salon_id": slot.salon.id, "service_id": slot.service.id,
            "starts_at": slot.starts_at.isoformat(), "ends_at": slot.ends_at.isoformat()})
    db.session.add(AdminAuditLog(action=action, result=result, object_type="waiting_list_operation",
        object_id=slot.event_reference if slot else None,
        new_values_json=__import__("json").dumps(payload, default=str, ensure_ascii=False)))


def process_released_slot(slot, *, administrator=None, entry_id=None, exclude_entry_ids=(), commit=True):
    _audit("waiting_list_opportunity_detected", slot=slot)
    candidates = ranked_entries(salon=slot.salon, service=slot.service, start=slot.starts_at)
    candidates = [item for item in candidates if item[0].id not in set(exclude_entry_ids)]
    if slot.staff:
        candidates = [item for item in candidates if item[1].id == slot.staff.id]
    if entry_id:
        candidates = [item for item in candidates if item[0].id == entry_id]
    _audit("waiting_list_scan", slot=slot, details={"considered": [item[0].id for item in candidates]})
    for entry, staff, _ in candidates:
        duration = staff_service_duration(staff, entry.service)
        if slot.starts_at + timedelta(minutes=duration) > slot.ends_at:
            continue
        offer, token = create_offer(entry, salon=slot.salon, staff=staff, start=slot.starts_at,
                                    ttl_minutes=current_app.config.get("WAITING_LIST_OFFER_TTL_MINUTES", 30),
                                    administrator=administrator)
        if offer:
            _audit("waiting_list_offer_created", slot=slot, details={"entry_id": entry.id, "offer_id": offer.id})
            notification = notify_waiting_list_offer(offer, token)
            if commit:
                db.session.commit()
            return {"slot": slot, "compatible_count": len(candidates), "offer": offer, "token": token, "notification": notification}
    if commit:
        db.session.commit()
    return {"slot": slot, "compatible_count": len(candidates), "offer": None, "token": None}


def safe_process_released_slot(slot, *, administrator=None):
    try:
        return process_released_slot(slot, administrator=administrator)
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Falha ao processar lista de espera para %s", slot.event_reference)
        try:
            _audit("waiting_list_processing_error", result="error", slot=slot)
            db.session.commit()
        except Exception:
            db.session.rollback()
        return {"slot": slot, "compatible_count": 0, "offer": None, "token": None, "error": True}


def slot_from_booking(booking, *, origin, reference=None):
    start = booking.appointment_datetime
    return ReleasedSlot(booking.salon, start, start + timedelta(minutes=booking.service_duration_minutes),
                        booking.service, booking.staff_member,
                        tuple(item.resource_id for item in booking.resources), origin,
                        reference or f"booking:{booking.id}")


def scan_waiting_list(*, days=30, administrator=None):
    now = datetime.now().replace(second=0, microsecond=0)
    created = considered = opportunities = whatsapp_sent = emails_sent = failures = ignored = 0
    retry_limit = current_app.config.get("WAITING_LIST_NOTIFICATION_RETRY_LIMIT", 3)
    expired_entries=WaitingListEntry.query.filter(WaitingListEntry.status.in_(("waiting","offered")),WaitingListEntry.valid_until.isnot(None),WaitingListEntry.valid_until < now.date()).all()
    for entry in expired_entries:
        entry.status="expired";_audit("waiting_list_entry_expired",details={"entry_id":entry.id,"valid_until":str(entry.valid_until)})
    if expired_entries: db.session.commit()
    for entry in expired_entries:
        notify_expired_entry(entry)
    pending_notifications = WaitingListOffer.query.filter_by(status="pending").filter(
        WaitingListOffer.whatsapp_sent_at.is_(None), WaitingListOffer.email_sent_at.is_(None),
        WaitingListOffer.notification_attempts < retry_limit,
    ).all()
    for offer in pending_notifications:
        token = renew_offer_token(offer)
        notification = notify_waiting_list_offer(offer, token) if token else None
        if notification:
            whatsapp_sent += int(notification.whatsapp_sent)
            emails_sent += int(notification.email_sent)
            failures += int(notification.failed)
            ignored += int(notification.ignored)
    waiting = WaitingListEntry.query.filter_by(status="waiting", contact_consent=True).order_by(
        WaitingListEntry.priority.desc(), WaitingListEntry.created_at, WaitingListEntry.id).all()
    for entry in waiting:
        salons = Salon.query.filter_by(is_active=True).all() if entry.any_salon else [entry.salon]
        for salon in filter(None, salons):
            for offset in range(days + 1):
                day = now.date() + timedelta(days=offset)
                for window_start, window_end in get_schedule_windows(salon, day, ONLINE_BOOKING):
                    cursor = max(window_start, now + timedelta(hours=2))
                    cursor = datetime.combine(cursor.date(), time()) + timedelta(
                        minutes=((cursor.hour * 60 + cursor.minute + 14) // 15) * 15)
                    while cursor < window_end:
                        considered += 1
                        ranked = ranked_entries(salon=salon, service=entry.service, start=cursor)
                        match = next((item for item in ranked if item[0].id == entry.id), None)
                        if match:
                            duration = staff_service_duration(match[1], entry.service)
                            slot = ReleasedSlot(salon, cursor, window_end, entry.service, match[1],
                                origin="scheduled_scan", event_reference=f"scan:{day.isoformat()}:{salon.id}:{entry.service_id}:{cursor.time()}")
                            opportunities += 1
                            result = process_released_slot(slot, administrator=administrator)
                            if result["offer"]:
                                created += 1
                                notification = result.get("notification")
                                if notification:
                                    whatsapp_sent += int(notification.whatsapp_sent)
                                    emails_sent += int(notification.email_sent)
                                    failures += int(notification.failed)
                                    ignored += int(notification.ignored)
                            break
                        cursor += timedelta(minutes=15)
                    if entry.status == "offered":
                        break
                if entry.status == "offered":
                    break
    _audit("waiting_list_scan_completed", details={"entries": len(waiting), "slots": considered, "opportunities": opportunities, "offers": created, "whatsapp_sent": whatsapp_sent, "emails_sent": emails_sent, "failures": failures, "ignored": ignored})
    db.session.commit()
    return {"entries": len(waiting), "slots": considered, "opportunities": opportunities, "offers": created, "whatsapp_sent": whatsapp_sent, "emails_sent": emails_sent, "failures": failures, "ignored": ignored}


def safe_scan_waiting_list(*, administrator=None, origin="system_event", days=30):
    try:
        result = scan_waiting_list(days=days, administrator=administrator)
        _audit("waiting_list_event_processed", details={"origin": origin, **result})
        db.session.commit()
        return result
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Falha na procura da lista de espera após %s", origin)
        try:
            _audit("waiting_list_processing_error", result="error", details={"origin": origin})
            db.session.commit()
        except Exception:
            db.session.rollback()
        return {"entries": 0, "slots": 0, "opportunities": 0, "offers": 0, "error": True}


def process_expired_and_advance():
    expired = WaitingListOffer.query.filter_by(status="pending").filter(WaitingListOffer.expires_at <= datetime.utcnow()).all()
    slots = [ReleasedSlot(o.salon, o.starts_at,
             o.starts_at + timedelta(minutes=staff_service_duration(o.staff_member, o.entry.service)),
             o.entry.service, o.staff_member, origin="offer_expired", event_reference=f"offer:{o.id}") for o in expired]
    count = expire_offers()
    advanced = whatsapp_sent = emails_sent = failures = ignored = 0
    for slot, expired_offer in zip(slots, expired):
        try:
            result = process_released_slot(slot, exclude_entry_ids=(expired_offer.entry_id,))
        except Exception:
            db.session.rollback()
            result = {"offer": None}
        if result["offer"]:
            advanced += 1
            notification = result.get("notification")
            if notification:
                whatsapp_sent += int(notification.whatsapp_sent)
                emails_sent += int(notification.email_sent)
                failures += int(notification.failed)
                ignored += int(notification.ignored)
            _audit("waiting_list_advanced_to_next", slot=slot, details={"offer_id": result["offer"].id})
            db.session.commit()
    return {"expired": count, "advanced": advanced, "whatsapp_sent": whatsapp_sent,
            "emails_sent": emails_sent, "failures": failures, "ignored": ignored}


def calendar_opportunities(selected_date):
    result = []
    entries = WaitingListEntry.query.filter_by(status="waiting", contact_consent=True).all()
    for entry in entries:
        salons = Salon.query.filter_by(is_active=True).all() if entry.any_salon else [entry.salon]
        for salon in filter(None, salons):
            for window_start, window_end in get_schedule_windows(salon, selected_date, ONLINE_BOOKING):
                cursor = window_start
                while cursor < window_end:
                    matches = ranked_entries(salon=salon, service=entry.service, start=cursor)
                    if matches:
                        key = (salon.id, cursor, entry.service_id)
                        existing = next((item for item in result if item["key"] == key), None)
                        if not existing:
                            result.append({"key": key, "salon": salon, "starts_at": cursor, "service": entry.service,
                                "staff": matches[0][1], "entries": [item[0] for item in matches]})
                        break
                    cursor += timedelta(minutes=15)
    return result
