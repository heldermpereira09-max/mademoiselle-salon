import os
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy.orm import joinedload

from .models.models import (
    Booking, Customer, CustomerSalonReviewState, Salon, SalonSchedulePeriod,
    Service, StaffBlock, StaffMember, StaffSchedulePeriod, WaitingListEntry, WaitingListOffer,
)


ACTIVE_STATUSES = {"pending", "confirmed"}
COMPLETED_STATUS = "completed"
CANCELLED_STATUSES = {"cancelled", "rejected"}


def parse_period(args, today=None):
    today = today or date.today()
    preset = args.get("period", "this_month")
    if args.get("start") and args.get("end"):
        try:
            start = datetime.strptime(args["start"], "%Y-%m-%d").date()
            end = datetime.strptime(args["end"], "%Y-%m-%d").date()
            if start <= end:
                return start, end, "custom"
        except ValueError:
            pass
    monday = today - timedelta(days=today.weekday())
    first_month = today.replace(day=1)
    presets = {
        "today": (today, today),
        "yesterday": (today - timedelta(days=1), today - timedelta(days=1)),
        "this_week": (monday, today),
        "previous_week": (monday - timedelta(days=7), monday - timedelta(days=1)),
        "this_month": (first_month, today),
        "this_year": (today.replace(month=1, day=1), today),
    }
    if preset == "previous_month":
        end = first_month - timedelta(days=1)
        return end.replace(day=1), end, preset
    return (*presets.get(preset, presets["this_month"]), preset if preset in presets else "this_month")


def previous_period(start, end):
    days = (end - start).days + 1
    return start - timedelta(days=days), start - timedelta(days=1)


def allowed_salon_ids(administrator):
    if administrator.is_superadmin or not administrator.primary_salon_id:
        return [row[0] for row in Salon.query.with_entities(Salon.id).all()]
    return [administrator.primary_salon_id]


def selected_ids(args, key, allowed=None):
    values = []
    for raw in args.getlist(key):
        for item in raw.split(","):
            try:
                values.append(int(item))
            except ValueError:
                continue
    values = list(dict.fromkeys(values))
    if allowed is not None:
        values = [value for value in values if value in allowed]
        return values or list(allowed)
    return values


def _money(value):
    return Decimal(value or 0).quantize(Decimal("0.01"))


def format_eur(value):
    text = f"{_money(value):,.2f}".replace(",", "X").replace(".", ",").replace("X", " ")
    return f"{text} €"


def _overlap_minutes(start, end, block_start, block_end):
    overlap_start, overlap_end = max(start, block_start), min(end, block_end)
    return max(0, int((overlap_end - overlap_start).total_seconds() // 60))


def availability_minutes(start, end, salon_ids, schedule_type="opening"):
    periods = SalonSchedulePeriod.query.filter(
        SalonSchedulePeriod.salon_id.in_(salon_ids),
        SalonSchedulePeriod.schedule_type == schedule_type,
        SalonSchedulePeriod.is_active.is_(True),
    ).all() if salon_ids else []
    by_key = defaultdict(list)
    for period in periods:
        by_key[(period.salon_id, period.weekday)].append(period)
    blocks = StaffBlock.query.filter(
        StaffBlock.is_active.is_(True), StaffBlock.staff_member_id.is_(None),
        (StaffBlock.salon_id.in_(salon_ids)) | (StaffBlock.salon_id.is_(None)),
        StaffBlock.starts_at < datetime.combine(end + timedelta(days=1), datetime.min.time()),
        StaffBlock.ends_at > datetime.combine(start, datetime.min.time()),
    ).all() if salon_ids else []
    total = 0
    day = start
    while day <= end:
        for salon_id in salon_ids:
            for period in by_key[(salon_id, day.weekday())]:
                window_start = datetime.combine(day, period.start_time)
                window_end = datetime.combine(day, period.end_time)
                available = int((window_end - window_start).total_seconds() // 60)
                for block in blocks:
                    if block.salon_id in (None, salon_id):
                        available -= _overlap_minutes(window_start, window_end, block.starts_at, block.ends_at)
                total += max(0, available)
        day += timedelta(days=1)
    return total


def staff_availability_minutes(start, end, staff_ids, salon_ids):
    result = {staff_id: 0 for staff_id in staff_ids}
    if not staff_ids:
        return result
    periods = StaffSchedulePeriod.query.filter(
        StaffSchedulePeriod.staff_member_id.in_(staff_ids),
        StaffSchedulePeriod.is_active.is_(True),
        (StaffSchedulePeriod.salon_id.in_(salon_ids)) | (StaffSchedulePeriod.salon_id.is_(None)),
    ).all()
    blocks = StaffBlock.query.filter(
        StaffBlock.staff_member_id.in_(staff_ids), StaffBlock.is_active.is_(True),
        StaffBlock.starts_at < datetime.combine(end + timedelta(days=1), datetime.min.time()),
        StaffBlock.ends_at > datetime.combine(start, datetime.min.time()),
    ).all()
    by_key = defaultdict(list)
    for period in periods:
        by_key[(period.staff_member_id, period.weekday)].append(period)
    day = start
    while day <= end:
        for staff_id in staff_ids:
            for period in by_key[(staff_id, day.weekday())]:
                window_start = datetime.combine(day, period.start_time)
                window_end = datetime.combine(day, period.end_time)
                available = int((window_end - window_start).total_seconds() // 60)
                if period.break_start and period.break_end:
                    available -= _overlap_minutes(window_start, window_end, datetime.combine(day, period.break_start), datetime.combine(day, period.break_end))
                for block in blocks:
                    if block.staff_member_id == staff_id:
                        available -= _overlap_minutes(window_start, window_end, block.starts_at, block.ends_at)
                result[staff_id] += max(0, available)
        day += timedelta(days=1)
    return result


def _booking_query(start, end, salon_ids, args):
    query = Booking.query.options(
        joinedload(Booking.salon), joinedload(Booking.service).joinedload(Service.category),
        joinedload(Booking.staff_member), joinedload(Booking.customer),
    ).filter(Booking.appointment_date.between(start, end), Booking.salon_id.in_(salon_ids))
    staff_ids = selected_ids(args, "staff_id")
    service_ids = selected_ids(args, "service_id")
    category_ids = selected_ids(args, "category_id")
    statuses = [item for item in args.getlist("status") if item]
    if staff_ids: query = query.filter(Booking.staff_member_id.in_(staff_ids))
    if service_ids: query = query.filter(Booking.service_id.in_(service_ids))
    if category_ids: query = query.join(Booking.service).filter(Service.category_id.in_(category_ids))
    if statuses: query = query.filter(Booking.status.in_(statuses))
    return query.order_by(Booking.appointment_date, Booking.appointment_time, Booking.id).all()


def _base_metrics(bookings, start, end, salon_ids, today=None):
    today = today or date.today()
    completed = [b for b in bookings if b.status == COMPLETED_STATUS]
    future = [b for b in bookings if b.status in ACTIVE_STATUSES and b.appointment_date >= today]
    cancelled = [b for b in bookings if b.status in CANCELLED_STATUSES]
    realized = sum((_money(b.service_price) for b in completed if b.service_price is not None), Decimal("0"))
    predicted = sum((_money(b.service_price) for b in future if b.service_price is not None), Decimal("0"))
    lost = sum((_money(b.service_price) for b in cancelled if b.service_price is not None), Decimal("0"))
    priced_completed = sum(1 for b in completed if b.service_price is not None)
    occupied = sum(b.service_duration_minutes or 0 for b in bookings if b.status in ACTIVE_STATUSES | {COMPLETED_STATUS})
    available = availability_minutes(start, end, salon_ids, "opening")
    return {
        "total": len(bookings), "completed": len(completed), "future": len(future),
        "confirmed": sum(b.status == "confirmed" for b in bookings),
        "cancelled": len(cancelled),
        "cancelled_client": sum(b.cancelled_by == "client" for b in cancelled),
        "cancelled_admin": sum(b.cancelled_by == "admin" for b in cancelled),
        "realized": realized, "predicted": predicted, "lost": lost,
        "potential": realized + predicted + lost,
        "average_ticket": realized / priced_completed if priced_completed else Decimal("0"),
        "occupied_minutes": occupied, "available_minutes": available,
        "occupancy": (Decimal(occupied) * 100 / available).quantize(Decimal("0.1")) if available else None,
        "cancellation_rate": (Decimal(len(cancelled)) * 100 / len(bookings)).quantize(Decimal("0.1")) if bookings else Decimal("0"),
    }


def _comparison(current, previous):
    result = {}
    for key in ("completed", "future", "cancelled", "realized", "predicted"):
        now, before = current[key], previous[key]
        difference = now - before
        result[key] = {
            "difference": difference,
            "percent": (Decimal(str(difference)) * 100 / Decimal(str(before))).quantize(Decimal("0.1")) if before else None,
            "direction": "up" if difference > 0 else "down" if difference < 0 else "same",
        }
    return result


def build_statistics(args, administrator, today=None):
    today = today or date.today()
    start, end, preset = parse_period(args, today)
    permitted = allowed_salon_ids(administrator)
    salon_ids = selected_ids(args, "salon_id", permitted)
    bookings = _booking_query(start, end, salon_ids, args)
    metrics = _base_metrics(bookings, start, end, salon_ids, today)
    previous_start, previous_end = previous_period(start, end)
    previous_bookings = _booking_query(previous_start, previous_end, salon_ids, args)
    previous = _base_metrics(previous_bookings, previous_start, previous_end, salon_ids, today)

    daily = defaultdict(lambda: {"bookings": 0, "realized": Decimal("0"), "predicted": Decimal("0")})
    services = defaultdict(lambda: {"bookings": 0, "completed": 0, "cancelled": 0, "value": Decimal("0"), "duration": 0, "prices": 0})
    salons = defaultdict(lambda: {"bookings": 0, "completed_value": Decimal("0"), "predicted": Decimal("0"), "cancelled": 0, "services": Counter()})
    staff = defaultdict(lambda: {"completed": 0, "future": 0, "cancelled": 0, "minutes": 0, "value": Decimal("0"), "services": Counter()})
    for booking in bookings:
        day = daily[booking.appointment_date.isoformat()]; day["bookings"] += 1
        price = _money(booking.service_price)
        if booking.status == COMPLETED_STATUS: day["realized"] += price
        if booking.status in ACTIVE_STATUSES and booking.appointment_date >= today: day["predicted"] += price
        name = booking.service.name_pt if booking.service else "Serviço removido"
        service = services[(booking.service_id, name, booking.salon.name)]
        service["bookings"] += 1; service["duration"] += booking.service_duration_minutes or 0
        if booking.service_price is not None: service["prices"] += 1
        if booking.status == COMPLETED_STATUS: service["completed"] += 1; service["value"] += price
        if booking.status in CANCELLED_STATUSES: service["cancelled"] += 1
        salon = salons[booking.salon_id]; salon["name"] = booking.salon.name; salon["active"] = booking.salon.is_active; salon["bookings"] += 1; salon["services"][name] += 1
        if booking.status == COMPLETED_STATUS: salon["completed_value"] += price
        if booking.status in ACTIVE_STATUSES and booking.appointment_date >= today: salon["predicted"] += price
        if booking.status in CANCELLED_STATUSES: salon["cancelled"] += 1
        staff_key = booking.staff_member_id or 0; member = staff[staff_key]; member["name"] = booking.staff_member.name if booking.staff_member else "Sem funcionária atribuída"; member["services"][name] += 1
        if booking.status == COMPLETED_STATUS: member["completed"] += 1; member["value"] += price
        if booking.status in ACTIVE_STATUSES and booking.appointment_date >= today: member["future"] += 1
        if booking.status in CANCELLED_STATUSES: member["cancelled"] += 1
        if booking.status in ACTIVE_STATUSES | {COMPLETED_STATUS}: member["minutes"] += booking.service_duration_minutes or 0

    customers_in_period = {b.customer_id for b in bookings if b.customer_id}
    completed_counts = Counter(b.customer_id for b in Booking.query.filter(Booking.customer_id.in_(customers_in_period), Booking.status == COMPLETED_STATUS, Booking.appointment_date <= end).all()) if customers_in_period else Counter()
    new_customers = Customer.query.filter(Customer.id.in_(customers_in_period), Customer.created_at < datetime.combine(end + timedelta(days=1), datetime.min.time()), Customer.created_at >= datetime.combine(start, datetime.min.time())).count() if customers_in_period else 0
    inactive_days = max(1, int(os.environ.get("CUSTOMER_INACTIVE_DAYS", "90")))
    last_completed = defaultdict(lambda: None)
    if customers_in_period:
        for booking in Booking.query.filter(Booking.customer_id.in_(customers_in_period), Booking.status == COMPLETED_STATUS).all():
            if last_completed[booking.customer_id] is None or booking.appointment_date > last_completed[booking.customer_id]: last_completed[booking.customer_id] = booking.appointment_date
    customer_metrics = {"new": new_customers, "recurring": sum(count >= 2 for count in completed_counts.values()), "single_visit": sum(count == 1 for count in completed_counts.values()), "inactive": sum(value and value < today - timedelta(days=inactive_days) for value in last_completed.values()), "inactive_days": inactive_days}
    new_customer_ids = {customer.id for customer in Customer.query.filter(Customer.id.in_(customers_in_period), Customer.created_at >= datetime.combine(start, datetime.min.time()), Customer.created_at < datetime.combine(end + timedelta(days=1), datetime.min.time())).all()} if customers_in_period else set()
    new_customers_by_salon = Counter(salon_id for salon_id, _ in {(b.salon_id, b.customer_id) for b in bookings if b.customer_id in new_customer_ids})

    entries = WaitingListEntry.query.filter(WaitingListEntry.created_at >= datetime.combine(start, datetime.min.time()), WaitingListEntry.created_at < datetime.combine(end + timedelta(days=1), datetime.min.time())).filter((WaitingListEntry.salon_id.in_(salon_ids)) | (WaitingListEntry.salon_id.is_(None))).all()
    entry_ids = [entry.id for entry in entries]
    offers = WaitingListOffer.query.filter(WaitingListOffer.entry_id.in_(entry_ids)).all() if entry_ids else []
    accepted = sum(offer.status == "accepted" and offer.booking_id is not None for offer in offers)
    eligible_entries = len([entry for entry in entries if entry.status != "cancelled"])
    entries_by_id = {entry.id: entry for entry in entries}
    offer_delays = [(offer.created_at - entries_by_id[offer.entry_id].created_at).total_seconds() / 3600 for offer in offers if offer.created_at and offer.entry_id in entries_by_id and entries_by_id[offer.entry_id].created_at]
    acceptance_delays = [(offer.responded_at - offer.created_at).total_seconds() / 3600 for offer in offers if offer.status == "accepted" and offer.responded_at and offer.created_at]
    demand_services = Counter(entry.service.name_pt for entry in entries if entry.service)
    demand_salons = Counter(entry.salon.name if entry.salon else "Qualquer salão" for entry in entries)
    waitlist = {"entries": len(entries), "active": sum(e.status in ("waiting", "offered") for e in entries), "cancelled": sum(e.status == "cancelled" for e in entries), "offers": len(offers), "accepted": accepted, "expired": sum(o.status == "expired" for o in offers), "conversion": (Decimal(accepted) * 100 / eligible_entries).quantize(Decimal("0.1")) if eligible_entries else None, "average_offer_hours": sum(offer_delays) / len(offer_delays) if offer_delays else None, "average_acceptance_hours": sum(acceptance_delays) / len(acceptance_delays) if acceptance_delays else None, "top_service": demand_services.most_common(1)[0][0] if demand_services else "—", "top_salon": demand_salons.most_common(1)[0][0] if demand_salons else "—"}

    review_states = CustomerSalonReviewState.query.filter(CustomerSalonReviewState.salon_id.in_(salon_ids)).all()
    review_sent = sum(b.whatsapp_review_request_sent_at is not None for b in bookings)
    state_by_pair = {(state.customer_id, state.salon_id): state for state in review_states}
    eligible_pairs = {(b.customer_id, b.salon_id) for b in bookings if b.status == COMPLETED_STATUS and b.customer_id}
    reviews = {"eligible": sum(not state_by_pair.get(pair) or (not state_by_pair[pair].reviewed_at and not state_by_pair[pair].limit_reached_at) for pair in eligible_pairs), "requests_sent": review_sent, "limit_reached": sum(s.limit_reached_at is not None and s.reviewed_at is None for s in review_states), "reviewed": sum(s.reviewed_at is not None for s in review_states), "suppressed": sum(s.reviewed_at is not None or s.limit_reached_at is not None for s in review_states)}

    for salon_id, row in salons.items():
        row["top_service"] = row["services"].most_common(1)[0][0] if row["services"] else "—"
        row["new_customers"] = new_customers_by_salon[salon_id]
        row["occupancy"] = _base_metrics([b for b in bookings if b.salon_id == salon_id], start, end, [salon_id], today)["occupancy"]
    staff_available = staff_availability_minutes(start, end, [key for key in staff if key], salon_ids)
    for key, row in staff.items():
        row["top_service"] = row["services"].most_common(1)[0][0] if row["services"] else "—"
        row["ticket"] = row["value"] / row["completed"] if row["completed"] else Decimal("0")
        row["available_minutes"] = staff_available.get(key, 0)
        row["occupancy"] = (Decimal(row["minutes"]) * 100 / row["available_minutes"]).quantize(Decimal("0.1")) if row["available_minutes"] else None
    service_rows = []
    for (service_id, name, salon_name), row in services.items():
        row.update({"service_id": service_id, "name": name, "salon": salon_name, "average_duration": row["duration"] / row["bookings"] if row["bookings"] else 0, "average_price": row["value"] / row["completed"] if row["completed"] else Decimal("0"), "share": (Decimal(row["bookings"]) * 100 / len(bookings)).quantize(Decimal("0.1")) if bookings else Decimal("0")}); service_rows.append(row)

    return {"start": start, "end": end, "preset": preset, "salon_ids": salon_ids, "metrics": metrics, "previous": previous, "comparison": _comparison(metrics, previous), "daily": sorted(daily.items()), "max_daily_bookings": max((row["bookings"] for row in daily.values()), default=0), "services": sorted(service_rows, key=lambda row: (-row["bookings"], row["name"])), "salons": sorted(salons.items()), "staff": sorted(staff.items()), "customers": customer_metrics, "waitlist": waitlist, "reviews": reviews, "bookings": bookings, "format_eur": format_eur}
