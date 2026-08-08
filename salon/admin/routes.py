from datetime import datetime, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from flask import (
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import joinedload

from . import admin
from .auth import ADMIN_SESSION_KEY, ADMIN_SESSION_VERSION_KEY, admin_required, get_current_admin, permission_required
from .security import audit_event
from ..app import db
from ..booking_validation import (
    is_outside_habitual_hours,
    valid_email,
    valid_phone,
    validate_booking_slot,
)
from ..booking_workflow import create_booking
from ..admin_booking_notifications import notify_admin_new_booking_safely
from ..consent_service import consent_authorized
from ..booking_cancellation import cancel_booking as cancel_booking_service, notify_booking_cancellation
from ..calendar_service import (
    build_calendar_day,
    build_calendar_month,
    build_calendar_week,
    localized_calendar_day_label,
    shift_month,
)
from ..customer_service import (
    normalize_phone,
    normalize_search_text,
    refresh_customer_booking_metrics,
)
from ..phone_numbers import country_for_phone, phone_country_choices
from ..email_policy import is_test_email_address
from ..graph import (
    GraphError,
    create_calendar_event,
    get_calendar_events,  # Compatibility seam; local availability does not call it.
    send_booking_updated_email,
    update_calendar_event,
)
from ..models.models import (
    AdminUser,
    Booking,
    Customer,
    Salon,
    Service,
    ServiceCategory,
    StaffMember,
    StaffBlock,
    Resource,
    BookingResource,
    WaitingListEntry,
    WaitingListOffer,
)
from ..statistics_service import ACTIVE_STATUSES, allowed_salon_ids, availability_minutes, format_eur
from ..staff_availability import salon_block_conflict, staff_service_duration, validate_staff_assignment
from ..opening_hours_service import (
    OPENING,
    ONLINE_BOOKING,
    SCHEDULE_TYPES,
    WEEKDAYS_PT,
    fits_schedule,
    parse_periods,
    replace_schedules,
    schedules_for_admin,
)
from ..whatsapp_service import (
    send_booking_update_whatsapp,
    send_whatsapp_with_email_fallback,
)
from ..waiting_list_operations import ReleasedSlot, calendar_opportunities, safe_process_released_slot, safe_scan_waiting_list


BOOKINGS_PER_PAGE = 20
QUARTER_HOUR_OPTIONS = tuple(f"{hour:02d}:{minute:02d}" for hour in range(24) for minute in (0,15,30,45))


def _authorized_admin_salon_ids():
    administrator = get_current_admin()
    if administrator and not administrator.is_superadmin and administrator.primary_salon_id:
        return {administrator.primary_salon_id}
    return {salon.id for salon in Salon.query.filter_by(is_active=True).all()}


def _require_booking_salon(booking):
    if booking.salon_id not in _authorized_admin_salon_ids():
        abort(403)
    return booking


def _outside_schedule_flags(salon, appointment_date, appointment_time, duration):
    return {
        "outside_online_hours": not fits_schedule(
            salon, appointment_date, appointment_time, duration, ONLINE_BOOKING
        ),
        "outside_opening_hours": not fits_schedule(
            salon, appointment_date, appointment_time, duration, OPENING
        ),
    }


def _opening_hours_page(salons, schedules, errors=None):
    return render_template(
        "admin/opening_hours.html",
        admin_user=get_current_admin(),
        salons=salons,
        schedules=schedules,
        schedule_sections=(
            (OPENING, "Horário de funcionamento"),
            (ONLINE_BOOKING, "Horário de marcações online"),
        ),
        weekdays=tuple(enumerate(WEEKDAYS_PT)),
        errors=errors or {},
    )


@admin.route("/opening-hours", methods=["GET", "POST"])
@admin_required
@permission_required("opening_hours", superadmin_only=True)
def opening_hours():
    salons = Salon.query.order_by(Salon.name, Salon.id).all()
    if request.method == "GET":
        return _opening_hours_page(salons, schedules_for_admin(salons))

    configuration = {
        schedule_type: {
            salon.id: {weekday: [] for weekday in range(7)}
            for salon in salons
        }
        for schedule_type in SCHEDULE_TYPES
    }
    display = {
        schedule_type: {
            salon.id: {weekday: [] for weekday in range(7)}
            for salon in salons
        }
        for schedule_type in SCHEDULE_TYPES
    }
    errors = {}
    for schedule_type in SCHEDULE_TYPES:
        for salon in salons:
            for weekday in range(7):
                key = f"{schedule_type}__{salon.id}__{weekday}"
                active = request.form.get(f"active__{key}") == "yes"
                starts = request.form.getlist(f"start__{key}")
                ends = request.form.getlist(f"end__{key}")
                display[schedule_type][salon.id][weekday] = list(
                    zip(starts, ends)
                ) if active else []
                periods, period_errors = parse_periods(starts, ends, active)
                configuration[schedule_type][salon.id][weekday] = periods
                if period_errors:
                    errors[key] = period_errors

    if errors:
        return _opening_hours_page(salons, display, errors)

    previous = schedules_for_admin(salons)
    try:
        replace_schedules(configuration)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Erro ao atualizar horários dos salões")
        errors["form"] = ["Não foi possível guardar os horários."]
        return _opening_hours_page(salons, display, errors)

    admin_user = get_current_admin()
    safe_scan_waiting_list(administrator=admin_user, origin="salon_opening_hours_changed")
    current_app.logger.info(
        "Horários alterados admin_id=%s admin=%s salons=%r previous=%r new=%r",
        admin_user.id,
        admin_user.email,
        [(salon.id, salon.name) for salon in salons],
        previous,
        schedules_for_admin(salons),
    )
    flash("Horários dos salões atualizados com sucesso.", "success")
    return redirect(url_for("admin.opening_hours"))


def _safe_next_url(value):
    if not value:
        return None

    parsed = urlsplit(value)
    if parsed.scheme or parsed.netloc or not value.startswith("/"):
        return None

    return value


@admin.route("/login", methods=["GET", "POST"])
def login():
    if get_current_admin() is not None:
        return redirect(url_for("admin.dashboard"))

    next_url = _safe_next_url(request.values.get("next"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        admin_user = AdminUser.query.filter_by(email=email).first()

        if admin_user and admin_user.locked_until and admin_user.locked_until > datetime.utcnow():
            audit_event("login", "locked", admin_user)
            flash("Conta temporariamente bloqueada. Tente novamente mais tarde.", "danger")
            return render_template("admin/login.html", next_url=next_url), 429

        if (
            admin_user is None
            or not admin_user.is_active
            or not admin_user.check_password(password)
        ):
            if admin_user:
                admin_user.failed_login_attempts += 1
                if admin_user.failed_login_attempts >= 5:
                    admin_user.locked_until = datetime.utcnow() + timedelta(minutes=15)
                db.session.commit()
            audit_event("login", "failed", admin_user)
            flash("Email ou palavra-passe inválidos.", "danger")
        else:
            session.clear()
            session[ADMIN_SESSION_KEY] = admin_user.id
            session[ADMIN_SESSION_VERSION_KEY] = admin_user.session_version
            session.permanent = True
            admin_user.last_login_at = datetime.utcnow()
            admin_user.last_login_ip = request.remote_addr
            admin_user.failed_login_attempts = 0
            admin_user.locked_until = None
            db.session.commit()
            audit_event("login", "success", admin_user)
            return redirect(next_url or url_for("admin.dashboard"))

    return render_template("admin/login.html", next_url=next_url)


@admin.route("/logout", methods=["POST"])
def logout():
    administrator = get_current_admin()
    if administrator:
        audit_event("logout", "success", administrator)
    session.pop(ADMIN_SESSION_KEY, None)
    session.pop(ADMIN_SESSION_VERSION_KEY, None)
    flash("Sessão terminada com sucesso.", "success")
    return redirect(url_for("admin.login"))


@admin.route("/")
@admin_required
@permission_required("dashboard")
def dashboard():
    now = datetime.now(ZoneInfo("Europe/Lisbon")).replace(tzinfo=None)
    administrator = get_current_admin()
    salon_ids = allowed_salon_ids(administrator)
    today_bookings = Booking.query.filter(
        Booking.appointment_date == now.date(), Booking.salon_id.in_(salon_ids)
    )
    bookings_today_count = today_bookings.count()
    upcoming_bookings = (
        today_bookings
        .filter(Booking.appointment_time >= now.time())
        .options(joinedload(Booking.service), joinedload(Booking.salon))
        .order_by(Booking.appointment_time, Booking.id)
        .limit(5)
        .all()
    )
    today_rows = today_bookings.all()
    predicted_today = sum((booking.service_price or 0 for booking in today_rows if booking.status in ACTIVE_STATUSES), 0)
    occupied_today = sum(booking.service_duration_minutes or 0 for booking in today_rows if booking.status in ACTIVE_STATUSES or booking.status == "completed")
    available_today = availability_minutes(now.date(), now.date(), salon_ids)
    occupancy_today = round(occupied_today * 100 / available_today, 1) if available_today else None
    recent_cancellations = Booking.query.filter(Booking.salon_id.in_(salon_ids), Booking.status.in_(("cancelled", "rejected")), Booking.appointment_date >= now.date() - timedelta(days=7)).count()
    active_waitlist = WaitingListEntry.query.filter(WaitingListEntry.status.in_(("waiting", "offered"))).filter((WaitingListEntry.salon_id.in_(salon_ids)) | (WaitingListEntry.salon_id.is_(None))).count()

    return render_template(
        "admin/dashboard.html",
        admin_user=administrator,
        bookings_today_count=bookings_today_count,
        upcoming_bookings=upcoming_bookings,
        predicted_today=format_eur(predicted_today),
        recent_cancellations=recent_cancellations,
        occupancy_today=occupancy_today,
        active_waitlist=active_waitlist,
    )


@admin.route("/calendar")
@admin_required
@permission_required("calendar")
def calendar():
    selected_text = request.args.get("date", "").strip()
    calendar_view = request.args.get("view", "day").strip().lower()
    if calendar_view not in ("day", "week", "month"):
        calendar_view = "day"
    today = datetime.now(ZoneInfo("Europe/Lisbon")).date()
    try:
        selected_date = (
            datetime.strptime(selected_text, "%Y-%m-%d").date()
            if selected_text else today
        )
    except ValueError:
        selected_date = today
        flash("A data indicada não é válida. Foi apresentado o dia de hoje.", "warning")

    administrator = get_current_admin()
    salon_query = Salon.query.filter_by(is_active=True)
    if not administrator.is_superadmin and administrator.primary_salon_id:
        salon_query = salon_query.filter_by(id=administrator.primary_salon_id)
    authorized_salons = salon_query.order_by(Salon.name).all()
    authorized_ids = {salon.id for salon in authorized_salons}
    requested_salon_ids = set(request.args.getlist("salon_ids", type=int))
    selected_salon_ids = sorted(requested_salon_ids & authorized_ids) if requested_salon_ids else sorted(authorized_ids)

    if calendar_view == "week":
        calendar_data = build_calendar_week(selected_date)
        previous_date = selected_date - timedelta(days=7)
        next_date = selected_date + timedelta(days=7)
    elif calendar_view == "month":
        calendar_data = build_calendar_month(selected_date)
        previous_date = shift_month(selected_date, -1)
        next_date = shift_month(selected_date, 1)
    else:
        calendar_data = build_calendar_day(selected_date)
        previous_date = selected_date - timedelta(days=1)
        next_date = selected_date + timedelta(days=1)
    if calendar_view == "day":
        calendar_data.lanes[:] = [lane for lane in calendar_data.lanes if lane.salon.id in selected_salon_ids]
    else:
        for day in calendar_data.days:
            day.events[:] = [event for event in day.events if event.booking.salon_id in selected_salon_ids]
            day.blocks[:] = [block for block in day.blocks if block.salon_id in selected_salon_ids]
    selected_staff_id = request.args.get("staff_id", type=int)
    staff_query = StaffMember.query.filter_by(is_active=True)
    if selected_staff_id:
        staff_query = staff_query.filter_by(id=selected_staff_id)
    staff_columns=[]
    if request.args.get("group") == "staff":
        day_start=datetime.combine(selected_date, datetime.min.time()); day_end=day_start+timedelta(days=1)
        for member in staff_query.order_by(StaffMember.display_order,StaffMember.id):
            staff_columns.append({"staff":member,"bookings":Booking.query.filter(Booking.staff_member_id==member.id,Booking.appointment_date==selected_date,Booking.salon_id.in_(selected_salon_ids)).order_by(Booking.appointment_time).all(),"blocks":StaffBlock.query.filter(StaffBlock.staff_member_id==member.id,StaffBlock.salon_id.in_(selected_salon_ids),StaffBlock.is_active.is_(True),StaffBlock.starts_at<day_end,StaffBlock.ends_at>day_start).all(),"periods":[p for p in member.schedule_periods if p.weekday==selected_date.weekday() and p.is_active]})

    return render_template(
        "admin/calendar.html",
        admin_user=get_current_admin(),
        calendar_view=calendar_view,
        calendar_data=calendar_data,
        calendar_day=calendar_data if calendar_view == "day" else None,
        staff_members=StaffMember.query.filter_by(is_active=True).order_by(StaffMember.name).all(),
        selected_staff_id=selected_staff_id,
        selected_salon_id=request.args.get("salon_id", type=int),
        authorized_salons=authorized_salons,
        selected_salon_ids=selected_salon_ids,
        calendar_salon_params=selected_salon_ids if requested_salon_ids else [],
        staff_columns=staff_columns,
        selected_date=selected_date,
        calendar_day_label=localized_calendar_day_label(selected_date),
        previous_date=previous_date,
        next_date=next_date,
        today=today,
        waitlist_opportunities=calendar_opportunities(selected_date) if calendar_view == "day" else [],
        waitlist_active_offers=WaitingListOffer.query.filter(
            WaitingListOffer.starts_at >= datetime.combine(selected_date, datetime.min.time()),
            WaitingListOffer.starts_at < datetime.combine(selected_date + timedelta(days=1), datetime.min.time()),
        ).order_by(WaitingListOffer.starts_at).all() if calendar_view == "day" else [],
    )
@admin.route("/bookings")
@admin_required
@permission_required("calendar")
def bookings():
    search = request.args.get("q", "").strip()
    period = request.args.get("period", "today")
    page = request.args.get("page", 1, type=int)
    unassigned = request.args.get("unassigned") == "yes"
    selected_date_text = request.args.get("date", "").strip()
    selected_salon_id = request.args.get("salon_id", type=int)
    selected_status = request.args.get("status", "").strip()
    selected_staff_id = request.args.get("staff_id", type=int)
    range_start_text = request.args.get("start", "").strip()
    range_end_text = request.args.get("end", "").strip()
    today = datetime.now(ZoneInfo("Europe/Lisbon")).date()

    query = Booking.query.options(
        joinedload(Booking.service),
        joinedload(Booking.salon),
    )
    query = query.filter(Booking.salon_id.in_(_authorized_admin_salon_ids()))

    if search:
        pattern = f"%{search}%"
        query = query.filter(
            db.or_(
                Booking.client_name.ilike(pattern),
                Booking.client_phone.ilike(pattern),
                Booking.client_email.ilike(pattern),
            )
        )
    if unassigned:
        query = query.filter(Booking.staff_member_id.is_(None))
    elif selected_staff_id:
        query = query.filter(Booking.staff_member_id == selected_staff_id)
    if selected_salon_id:
        query = query.filter(Booking.salon_id == selected_salon_id)
    if selected_status:
        query = query.filter(Booking.status == selected_status)

    selected_date = None
    if selected_date_text:
        try:
            selected_date = datetime.strptime(selected_date_text, "%Y-%m-%d").date()
            query = query.filter(Booking.appointment_date == selected_date)
            period = "date"
        except ValueError:
            selected_date_text = ""
    range_applied = False
    if range_start_text and range_end_text:
        try:
            range_start = datetime.strptime(range_start_text, "%Y-%m-%d").date()
            range_end = datetime.strptime(range_end_text, "%Y-%m-%d").date()
            if range_start <= range_end:
                query = query.filter(Booking.appointment_date.between(range_start, range_end))
                period = "all"
                range_applied = True
        except ValueError:
            range_start_text = range_end_text = ""
    if selected_date:
        pass
    elif range_applied:
        pass
    elif period == "today":
        query = query.filter(Booking.appointment_date == today)
    elif period == "tomorrow":
        query = query.filter(
            Booking.appointment_date == today + timedelta(days=1)
        )
    elif period == "week":
        week_start = today - timedelta(days=today.weekday())
        week_end = week_start + timedelta(days=6)
        query = query.filter(
            Booking.appointment_date.between(week_start, week_end)
        )
    elif period != "all":
        period = "today"
        query = query.filter(Booking.appointment_date == today)

    pagination = (
        query
        .order_by(
            Booking.appointment_date,
            Booking.appointment_time,
            Booking.id,
        )
        .paginate(
            page=max(page, 1),
            per_page=BOOKINGS_PER_PAGE,
            error_out=False,
        )
    )

    return render_template(
        "admin/bookings.html",
        admin_user=get_current_admin(),
        pagination=pagination,
        bookings=pagination.items,
        search=search,
        period=period,
        unassigned=unassigned,
        selected_date=selected_date,
        selected_salon_id=selected_salon_id,
        selected_status=selected_status,
        range_start=range_start_text,
        range_end=range_end_text,
        selected_staff_id=selected_staff_id,
        salons=Salon.query.filter_by(is_active=True).order_by(Salon.name).all(),
        staff_members=StaffMember.query.filter_by(is_active=True).order_by(StaffMember.name).all(),
        today=today,
        previous_booking_date=selected_date - timedelta(days=1) if selected_date else None,
        next_booking_date=selected_date + timedelta(days=1) if selected_date else None,
    )


@admin.route("/bookings/<int:booking_id>")
@admin_required
@permission_required("calendar")
def booking_detail(booking_id):
    booking = (
        Booking.query
        .options(joinedload(Booking.service), joinedload(Booking.salon))
        .filter_by(id=booking_id)
        .first_or_404()
    )
    _require_booking_salon(booking)

    return_to = _safe_next_url(request.args.get("return_to"))

    schedule_flags = _outside_schedule_flags(
        booking.salon,
        booking.appointment_date,
        booking.appointment_time,
        booking.service_duration_minutes,
    )
    return render_template(
        "admin/booking_detail.html",
        admin_user=get_current_admin(),
        booking=booking,
        outside_habitual_hours=is_outside_habitual_hours(
            booking.salon,
            booking.appointment_date,
            booking.appointment_time,
            booking.service_duration_minutes,
        ),
        **schedule_flags,
        return_to=return_to,
    )


@admin.route("/bookings/<int:booking_id>/cancel", methods=["POST"])
@permission_required("booking_cancel")
def booking_cancel(booking_id):
    booking = _require_booking_salon(Booking.query.filter_by(id=booking_id).first_or_404())
    if booking.status in ("cancelled", "rejected"):
        return redirect(url_for("admin.booking_detail", booking_id=booking.id))
    result = cancel_booking_service(
        booking, origin="admin", reason=request.form.get("reason", "").strip(),
        administrator=get_current_admin())
    outlook_pending = result.booking.cancellation_outlook_status == "failed"
    flash(
        f"Marcação cancelada no sistema. Notificação: {result.notification_status}."
        + (" A remoção no Outlook ficou pendente de nova tentativa." if outlook_pending else ""),
        "warning" if outlook_pending else "success",
    )
    return redirect(url_for("admin.booking_detail", booking_id=booking.id))


@admin.route("/bookings/<int:booking_id>/resync-outlook", methods=["POST"])
@permission_required("booking_edit")
def booking_resync_outlook(booking_id):
    booking = _require_booking_salon(Booking.query.filter_by(id=booking_id).first_or_404())
    booking.outlook_sync_attempted_at = datetime.utcnow()
    try:
        if booking.outlook_event_id:
            _update_outlook_event(
                booking, booking.salon, booking.service, booking.appointment_date,
                booking.appointment_time, booking.notes,
                booking.service_duration_minutes,
            )
        else:
            start_datetime = datetime.combine(booking.appointment_date, booking.appointment_time)
            booking.outlook_event_id = create_calendar_event(
                salon_name=booking.salon.name,
                salon_address=booking.salon.address,
                service_name=booking.service.name_pt,
                client_name=booking.client_name,
                client_phone=booking.client_phone,
                client_email=booking.client_email,
                notes=booking.notes,
                start_datetime=start_datetime,
                end_datetime=start_datetime + timedelta(minutes=booking.service_duration_minutes),
            )
        booking.outlook_sync_status = "synced"
        booking.outlook_sync_error = None
        category = "success"
        message = "Sincronização com o Outlook concluída."
    except GraphError as error:
        booking.outlook_sync_status = "failed_sync"
        booking.outlook_sync_error = str(error)[:500]
        category = "warning"
        message = "A sincronização voltou a falhar; a marcação local mantém-se válida."
    db.session.commit()
    flash(message, category)
    return redirect(url_for("admin.booking_detail", booking_id=booking.id))


@admin.route("/bookings/<int:booking_id>/retry-admin-notification", methods=["POST"])
@permission_required("booking_notification_retry", superadmin_only=True)
def booking_retry_admin_notification(booking_id):
    booking = _require_booking_salon(Booking.query.filter_by(id=booking_id).first_or_404())
    administrator = get_current_admin()
    if booking.booking_source != "website":
        audit_event("admin_new_booking_notification_manual_retry", "denied", administrator,
                    "booking", booking.id, new={"reason": "not_public_booking"})
        abort(400, description="A notificação aplica-se apenas a marcações públicas.")
    if request.form.get("confirmed") != "yes":
        audit_event("admin_new_booking_notification_manual_retry", "denied", administrator,
                    "booking", booking.id, new={"reason": "confirmation_required"})
        abort(400, description="Confirmação obrigatória.")
    if booking.admin_notification_status == "sent":
        audit_event("admin_new_booking_notification_manual_retry", "denied", administrator,
                    "booking", booking.id, new={"reason": "already_sent"})
        flash("A notificação interna já foi enviada; não foi criado um duplicado.", "warning")
        return redirect(url_for("admin.booking_detail", booking_id=booking.id))
    if booking.admin_notification_status not in ("pending", "failed", "not_configured"):
        audit_event("admin_new_booking_notification_manual_retry", "denied", administrator,
                    "booking", booking.id, new={"reason": "state_not_retryable"})
        abort(400, description="O estado atual não permite reenvio.")
    status = notify_admin_new_booking_safely(
        booking, administrator=administrator, manual=True)
    flash(
        "Notificação interna enviada." if status == "sent"
        else "Não foi possível enviar; o estado ficou guardado para diagnóstico.",
        "success" if status == "sent" else "warning",
    )
    return redirect(url_for("admin.booking_detail", booking_id=booking.id))


@admin.route("/bookings/<int:booking_id>/resend-cancellation", methods=["POST"])
@permission_required("booking_cancel")
def booking_resend_cancellation(booking_id):
    booking = _require_booking_salon(Booking.query.filter_by(id=booking_id, status="cancelled").first_or_404())
    previous = booking.cancellation_notification_status
    status = notify_booking_cancellation(booking, manual=True)
    audit_event("resend_booking_cancellation_notification", administrator=get_current_admin(),
                object_type="booking", object_id=booking.id,
                old={"status": previous}, new={"status": status})
    db.session.commit()
    flash(f"Notificação de cancelamento: {status}.", "success" if status in ("whatsapp_sent", "email_fallback_sent") else "warning")
    return redirect(url_for("admin.booking_detail", booking_id=booking.id))


def _booking_new_form(
    form_data=None,
    field_errors=None,
    outside_habitual_hours=False,
    outside_opening_hours=False,
    blocked_slot=False,
):
    form_data=form_data or {}
    return render_template(
        "admin/booking_new.html",
        admin_user=get_current_admin(),
        salons=Salon.query.order_by(Salon.name).all(),
        services=(
            Service.query
            .join(ServiceCategory)
            .filter(
                Service.active.is_(True),
                ServiceCategory.is_active.is_(True),
            )
            .order_by(
                ServiceCategory.salon_id,
                ServiceCategory.display_order,
                Service.display_order,
                Service.id,
            )
            .all()
        ),
        staff_members=StaffMember.query.filter_by(is_active=True).order_by(StaffMember.display_order, StaffMember.name).all(),
        resources=Resource.query.filter_by(is_active=True).order_by(Resource.salon_id,Resource.display_order,Resource.id).all(),
        quarter_hour_options=QUARTER_HOUR_OPTIONS,
        form_data=form_data,
        field_errors=field_errors or {},
        outside_habitual_hours=outside_habitual_hours,
        outside_opening_hours=outside_opening_hours,
        blocked_slot=blocked_slot,
        today=datetime.now(ZoneInfo("Europe/Lisbon")).date().isoformat(),
        phone_countries=phone_country_choices("pt"),
    )


def _customer_search_payload(customer):
    important_notes = next(
        (booking.notes for booking in sorted(customer.bookings, key=lambda item: item.created_at or datetime.min, reverse=True) if booking.notes),
        None,
    )
    return {
        "id": customer.id,
        "name": customer.name,
        "phone": customer.phone,
        "phone_country": country_for_phone(customer.phone),
        "email": customer.email or "",
        "language": customer.preferred_language or "pt",
        "last_visit": (
            customer.last_visit.strftime("%d/%m/%Y")
            if customer.last_visit else None
        ),
        "total_bookings": customer.total_bookings or 0,
        "important_notes": important_notes,
    }


@admin.route("/customers/search")
@admin_required
def customer_search():
    administrator=get_current_admin()
    if not (administrator.can("customers") or administrator.can("booking_create")):
        audit_event("permission_denied","denied",administrator,"permission","customer_search")
        abort(403)
    query = request.args.get("q", "").strip()
    if not query:
        return {"results": [], "allow_new": True}

    normalized_query = normalize_search_text(query)
    phone_query = "".join(character for character in query if character.isdigit())
    filters = [
        Customer.search_name.contains(normalized_query, autoescape=True),
        db.func.lower(Customer.email).contains(query.lower(), autoescape=True),
    ]
    if phone_query:
        filters.append(Customer.phone_normalized.contains(phone_query))

    prefix = f"{normalized_query}%"
    customers = (
        Customer.query
        .filter(db.or_(*filters))
        .order_by(
            db.case(
                (Customer.search_name == normalized_query, 0),
                (Customer.search_name.like(prefix), 1),
                else_=2,
            ),
            Customer.name,
            Customer.id,
        )
        .limit(10)
        .all()
    )
    return {
        "results": [_customer_search_payload(customer) for customer in customers],
        "allow_new": True,
    }


@admin.route("/bookings/new", methods=["GET", "POST"])
@admin_required
@permission_required("booking_create")
def booking_new():
    if request.method == "GET":
        prefill = {}
        requested_date = request.args.get("date", "").strip()
        requested_time = request.args.get("time", "").strip()
        requested_salon_id = request.args.get("salon_id", type=int)
        try:
            if requested_date:
                datetime.strptime(requested_date, "%Y-%m-%d")
                prefill["appointment_date"] = requested_date
        except ValueError:
            pass
        try:
            if requested_time:
                datetime.strptime(requested_time, "%H:%M")
                prefill["appointment_time"] = requested_time
        except ValueError:
            pass
        selected_salon = None
        if (
            requested_salon_id is not None
            and db.session.get(Salon, requested_salon_id) is not None
        ):
            prefill["salon_id"] = requested_salon_id
            selected_salon = db.session.get(Salon, requested_salon_id)
        outside_habitual_hours = False
        outside_opening_hours = False
        if (
            selected_salon is not None
            and prefill.get("appointment_date")
            and prefill.get("appointment_time")
        ):
            flags = _outside_schedule_flags(
                selected_salon,
                datetime.strptime(
                    prefill["appointment_date"], "%Y-%m-%d"
                ).date(),
                datetime.strptime(prefill["appointment_time"], "%H:%M").time(),
                15,
            )
            outside_habitual_hours = flags["outside_online_hours"]
            outside_opening_hours = flags["outside_opening_hours"]
        return _booking_new_form(
            prefill,
            outside_habitual_hours=outside_habitual_hours,
            outside_opening_hours=outside_opening_hours,
        )

    form = request.form
    errors = {}
    salon = db.session.get(Salon, form.get("salon_id", type=int))
    if salon is None:
        errors["salon_id"] = "Selecione um salão válido."

    customer_id = form.get("customer_id", type=int)
    customer = db.session.get(Customer, customer_id) if customer_id else None
    if customer_id and customer is None:
        errors["customer_id"] = "Selecione uma cliente válida."

    client_name = form.get("client_name", "").strip()
    client_phone = form.get("client_phone", "").strip()
    phone_country = form.get("phone_country", "PT")
    client_email = form.get("client_email", "").strip()
    language = form.get("language", "pt")
    if customer is not None:
        client_name = client_name or customer.name
        client_phone = client_phone or customer.phone
        client_email = client_email or (customer.email or "")

    if client_email and is_test_email_address(client_email) and not current_app.config.get("TESTING"):
        flash(
            "Aviso: endereço de email de teste. O email será ignorado e não será enviado pelo Microsoft Graph.",
            "warning",
        )

    normalized_phone = normalize_phone(client_phone, phone_country)

    if not client_name:
        errors["client_name"] = "Introduza o nome da cliente."
    if not valid_phone(client_phone) or not normalized_phone:
        errors["client_phone"] = (
            "O número não é válido para o país selecionado."
            if not client_phone.startswith(("+", "00"))
            else "Introduza um número de telemóvel válido."
        )
    if not valid_email(client_email):
        errors["client_email"] = "Introduza um email válido."
    if language not in ("pt", "en"):
        errors["language"] = "Selecione um idioma válido."

    service = None
    service_id = form.get("service_id", type=int)
    if salon is not None and service_id:
        service = (
            Service.query
            .join(ServiceCategory)
            .filter(
                Service.id == service_id,
                ServiceCategory.salon_id == salon.id,
                ServiceCategory.is_active.is_(True),
                Service.active.is_(True),
            )
            .first()
        )
    if service is None:
        errors["service_id"] = "Selecione um serviço válido deste salão."
    staff_member_id = form.get("staff_member_id", type=int)
    staff_member = db.session.get(StaffMember, staff_member_id) if staff_member_id else None
    resource_ids=form.getlist("resource_ids",type=int)

    appointment_date = appointment_time = None
    try:
        appointment_date = datetime.strptime(
            form.get("appointment_date", ""), "%Y-%m-%d"
        ).date()
    except ValueError:
        errors["appointment_date"] = "Introduza uma data válida."
    try:
        appointment_time = datetime.strptime(
            form.get("appointment_time", ""), "%H:%M"
        ).time()
    except ValueError:
        errors["appointment_time"] = "Introduza uma hora válida."

    outside_habitual_hours = False
    outside_opening_hours = False
    blocked_slot = False
    block_override = False
    if not errors:
        flags = _outside_schedule_flags(
            salon,
            appointment_date,
            appointment_time,
            service.duration_minutes,
        )
        outside_habitual_hours = flags["outside_online_hours"]
        outside_opening_hours = flags["outside_opening_hours"]
        if (
            (outside_habitual_hours or outside_opening_hours)
            and form.get("confirm_outside_habitual") != "yes"
        ):
            errors["outside_habitual_hours"] = (
                "Confirme a marcação fora do horário habitual."
            )

    if not errors:
        slot_start=datetime.combine(appointment_date,appointment_time)
        slot_end=slot_start+timedelta(minutes=service.duration_minutes)
        blocked_slot=bool(salon_block_conflict(salon,slot_start,slot_end))
        if blocked_slot:
            administrator=get_current_admin()
            block_override=administrator.is_superadmin and form.get("confirm_block_override")=="yes"
            if not administrator.is_superadmin:
                errors["appointment_time"]="O salão possui um bloqueio neste período."
            elif not block_override:
                errors["block_override"]="Confirme explicitamente a marcação durante o período bloqueado."
    if not errors:
        if staff_member:
            staff_errors = validate_staff_assignment(
                staff_member, salon, service,
                datetime.combine(appointment_date, appointment_time),
                explicit_resource_ids=resource_ids,
                ignore_salon_blocks=block_override,
            )
            if staff_errors:
                errors["staff_member_id"] = " ".join(staff_errors)
    if not errors:
        slot_errors = validate_booking_slot(
            salon, service, appointment_date, appointment_time,
            enforce_habitual_hours=False, ignore_salon_blocks=block_override)
        if slot_errors: errors["appointment_time"] = " ".join(slot_errors)

    if errors:
        db.session.rollback()
        return _booking_new_form(
            form,
            errors,
            outside_habitual_hours=outside_habitual_hours,
            outside_opening_hours=outside_opening_hours,
            blocked_slot=blocked_slot,
        )

    if customer is not None:
        customer.name = client_name
        customer.search_name = normalize_search_text(client_name)
        customer.phone = normalized_phone
        customer.phone_normalized = normalized_phone
        if client_email:
            customer.email = client_email
        customer.preferred_language = language

    try:
        creation = create_booking(
            salon=salon,
            service=service,
            customer=customer,
            client_name=client_name,
            client_phone=client_phone,
            phone_country=phone_country,
            client_email=client_email,
            language=language,
            appointment_date=appointment_date,
            appointment_time=appointment_time,
            notes=form.get("notes", "").strip(),
            staff_member=staff_member,
            resource_ids=resource_ids,
            ignore_salon_blocks=block_override,
            consent_choices=None,
            operational_channels=None,
            booking_source="admin",
        )
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception(
            "Erro ao guardar nova marcação administrativa"
        )
        errors["form"] = "Não foi possível guardar a marcação."
        return _booking_new_form(form, errors)

    if creation.outlook_synced:
        flash("Marcação criada com sucesso.", "success")
    else:
        flash(
            "A marcação foi guardada, mas está pendente de sincronização "
            "com o Outlook.",
            "warning",
        )
    if block_override:
        audit_event("booking_override_blocks","success",get_current_admin(),"booking",creation.booking.id,
                    new={"salon_id":salon.id,"appointment":creation.booking.appointment_datetime.isoformat()})
    return redirect(
        url_for("admin.booking_detail", booking_id=creation.booking.id)
    )

def _booking_edit_form(
    booking,
    services,
    form_data,
    errors,
    return_to,
    outside_habitual_hours=False,
    outside_opening_hours=False,
    blocked_slot=False,
):
    return render_template(
        "admin/booking_edit.html",
        admin_user=get_current_admin(),
        booking=booking,
        salons=Salon.query.order_by(Salon.name, Salon.id).all(),
        services=services,
        staff_members=StaffMember.query.filter_by(is_active=True).order_by(StaffMember.display_order, StaffMember.name).all(),
        resources=Resource.query.filter_by(is_active=True).order_by(Resource.salon_id,Resource.display_order,Resource.id).all(),
        form_data=form_data,
        errors=errors,
        outside_habitual_hours=outside_habitual_hours,
        outside_opening_hours=outside_opening_hours,
        blocked_slot=blocked_slot,
        return_to=return_to,
        quarter_hour_options=QUARTER_HOUR_OPTIONS,
        phone_countries=phone_country_choices("pt"),
    )


def _update_outlook_event(
    booking,
    salon,
    service,
    appointment_date,
    appointment_time,
    notes,
    duration_minutes=None,
):
    start_datetime = datetime.combine(appointment_date, appointment_time)
    end_datetime = start_datetime + timedelta(
        minutes=duration_minutes or service.duration_minutes
    )
    update_calendar_event(
        event_id=booking.outlook_event_id,
        salon_name=salon.name,
        salon_address=salon.address,
        service_name=service.name_pt,
        client_name=booking.client_name,
        client_phone=booking.client_phone,
        client_email=booking.client_email,
        notes=notes,
        start_datetime=start_datetime,
        end_datetime=end_datetime,
    )


@admin.route("/bookings/<int:booking_id>/edit", methods=["GET", "POST"])
@admin_required
@permission_required("booking_edit")
def booking_edit(booking_id):
    booking = (
        Booking.query
        .options(
            joinedload(Booking.customer),
            joinedload(Booking.service),
            joinedload(Booking.salon),
        )
        .filter_by(id=booking_id)
        .first_or_404()
    )
    services = (
        Service.query
        .join(ServiceCategory)
        .filter(
            db.or_(
                Service.id == booking.service_id,
                db.and_(
                    Service.active.is_(True),
                    ServiceCategory.is_active.is_(True),
                ),
            ),
        )
        .order_by(Service.name_pt, Service.id)
        .all()
    )
    return_to = _safe_next_url(request.values.get("return_to"))

    if request.method == "GET":
        form_data = {
            "salon_id": str(booking.salon_id),
            "service_id": str(booking.service_id),
            "appointment_date": booking.appointment_date.isoformat(),
            "appointment_time": booking.appointment_time.strftime("%H:%M"),
            "notes": booking.notes or "",
            "staff_member_id": str(booking.staff_member_id or ""),
            "resource_ids": [item.resource_id for item in booking.resources],
            "client_phone": booking.client_phone,
            "phone_country": country_for_phone(booking.client_phone),
        }
        flags = _outside_schedule_flags(
            booking.salon,
            booking.appointment_date,
            booking.appointment_time,
            booking.service_duration_minutes,
        )
        return _booking_edit_form(
            booking,
            services,
            form_data,
            [],
            return_to,
            outside_habitual_hours=flags["outside_online_hours"],
            outside_opening_hours=flags["outside_opening_hours"],
        )

    form_data = request.form
    salon_id = request.form.get("salon_id", type=int) or booking.salon_id
    salon = db.session.get(Salon, salon_id)
    service_id = request.form.get("service_id", type=int)
    staff_member_id = request.form.get("staff_member_id", type=int)
    staff_member = db.session.get(StaffMember, staff_member_id) if staff_member_id else None
    resource_ids=request.form.getlist("resource_ids",type=int)
    appointment_date_text = request.form.get(
        "appointment_date", ""
    ).strip()
    appointment_time_text = request.form.get(
        "appointment_time", ""
    ).strip()
    notes = request.form.get("notes", "").strip()
    client_phone = request.form.get("client_phone", booking.client_phone).strip()
    phone_country = request.form.get("phone_country", country_for_phone(booking.client_phone))
    normalized_phone = normalize_phone(client_phone, phone_country)
    errors = []

    if not normalized_phone:
        errors.append("Introduza um número de telemóvel válido.")

    if salon is None:
        errors.append("Selecione um salão válido.")

    service = (
        Service.query
        .join(ServiceCategory)
        .filter(
            Service.id == service_id,
            ServiceCategory.salon_id == salon_id,
            db.or_(
                Service.id == booking.service_id,
                db.and_(
                    Service.active.is_(True),
                    ServiceCategory.is_active.is_(True),
                ),
            ),
        )
        .first()
    )
    if service is None:
        errors.append("Selecione um serviço válido deste salão.")

    appointment_date = None
    appointment_time = None
    try:
        appointment_date = datetime.strptime(
            appointment_date_text, "%Y-%m-%d"
        ).date()
    except ValueError:
        errors.append("Introduza uma data válida.")

    try:
        appointment_time = datetime.strptime(
            appointment_time_text, "%H:%M"
        ).time()
    except ValueError:
        errors.append("Introduza uma hora válida.")

    effective_duration = staff_service_duration(staff_member, service) if staff_member and service else (service.duration_minutes if service else 0)
    blocked_slot=False;block_override=False
    if not errors:
        slot_start = datetime.combine(appointment_date, appointment_time)
        slot_end = slot_start + timedelta(
            minutes=effective_duration
        )
        now_lisbon = datetime.now(
            ZoneInfo("Europe/Lisbon")
        ).replace(tzinfo=None)
        if appointment_time.minute % 15 != 0 or appointment_time.second:
            errors.append(
                "Escolha um horário em intervalos de 15 minutos."
            )

        if slot_start < now_lisbon + timedelta(hours=2):
            errors.append(
                "A marcação deve ter pelo menos 2 horas de antecedência."
            )
    if not errors:
        blocked_slot=bool(salon_block_conflict(salon,slot_start,slot_end))
        if blocked_slot:
            administrator=get_current_admin();block_override=administrator.is_superadmin and request.form.get("confirm_block_override")=="yes"
            if not administrator.is_superadmin: errors.append("O salão possui um bloqueio neste período.")
            elif not block_override: errors.append("Confirme explicitamente a alteração para o período bloqueado.")
    if not errors and staff_member:
        errors.extend(validate_staff_assignment(staff_member,salon,service,slot_start,
            exclude_booking_id=booking.id,explicit_resource_ids=resource_ids,
            ignore_salon_blocks=block_override))

    outside_habitual_hours = False
    outside_opening_hours = False
    if not errors:
        flags = _outside_schedule_flags(
            salon,
            appointment_date,
            appointment_time,
            service.duration_minutes,
        )
        outside_habitual_hours = flags["outside_online_hours"]
        outside_opening_hours = flags["outside_opening_hours"]
        schedule_changed = (
            salon.id != booking.salon_id
            or service.id != booking.service_id
            or appointment_date != booking.appointment_date
            or appointment_time != booking.appointment_time
        )
        if (
            (outside_habitual_hours or outside_opening_hours)
            and schedule_changed
            and request.form.get("confirm_outside_habitual") != "yes"
        ):
            errors.append("Confirme a marcação fora do horário habitual.")

    if not errors:
        Salon.query.filter_by(
            id=salon.id
        ).with_for_update().one()

        existing_bookings = (
            Booking.query
            .filter(
                Booking.id != booking.id,
                Booking.salon_id == salon.id,
                Booking.appointment_date == appointment_date,
                Booking.status.notin_(["cancelled", "rejected"]),
            )
            .all()
        )
        for existing_booking in existing_bookings:
            existing_start = datetime.combine(
                appointment_date,
                existing_booking.appointment_time,
            )
            existing_end = existing_start + timedelta(
                minutes=existing_booking.service_duration_minutes
            )
            if slot_start < existing_end and slot_end > existing_start:
                errors.append(
                    "Este horário já não está disponível. "
                    "Escolha outro horário."
                )
                break

    if errors:
        db.session.rollback()
        return _booking_edit_form(
            booking,
            services,
            form_data,
            errors,
            return_to,
            outside_habitual_hours=outside_habitual_hours,
            outside_opening_hours=outside_opening_hours,
            blocked_slot=blocked_slot,
        )

    previous = {
        "salon": booking.salon,
        "service": booking.service,
        "appointment_date": booking.appointment_date,
        "appointment_time": booking.appointment_time,
        "notes": booking.notes or "",
        "staff_member": booking.staff_member,
        "duration": booking.service_duration_minutes,
        "resource_ids": tuple(item.resource_id for item in booking.resources),
    }

    try:
        booking.salon = salon
        booking.service = service
        booking.service_price = service.price
        booking.service_duration_minutes = service.duration_minutes
        booking.service_duration_minutes = effective_duration
        booking.staff_member = staff_member
        booking.resources.clear()
        if staff_member:
            from ..staff_availability import select_resources
            selected_resources,_=select_resources(staff_member,salon,service,datetime.combine(appointment_date,appointment_time),effective_duration,resource_ids,booking.id,ignore_salon_blocks=block_override)
            for resource in selected_resources: booking.resources.append(BookingResource(resource_id=resource.id))
        booking.appointment_date = appointment_date
        booking.appointment_time = appointment_time
        booking.notes = notes
        booking.client_phone = normalized_phone
        if booking.customer:
            booking.customer.phone = normalized_phone
            booking.customer.phone_normalized = normalized_phone
        booking.outlook_sync_status = "pending_sync"
        booking.outlook_sync_error = None
        refresh_customer_booking_metrics(booking.customer)
        db.session.commit()
        try:
            booking.outlook_sync_attempted_at=datetime.utcnow()
            _update_outlook_event(booking,salon,service,appointment_date,
                appointment_time,notes,effective_duration)
            booking.outlook_sync_status="synced";booking.outlook_sync_error=None
        except GraphError as sync_error:
            current_app.logger.exception("Erro ao sincronizar alteração Outlook da marcação %s",booking.id)
            booking.outlook_sync_status="failed_sync";booking.outlook_sync_error=str(sync_error)[:500]
        db.session.commit()
        if block_override:
            audit_event("booking_edit_override_blocks","success",get_current_admin(),"booking",booking.id,
                        new={"salon_id":salon.id,"appointment":booking.appointment_datetime.isoformat()})
        released = ReleasedSlot(
            previous["salon"],
            datetime.combine(previous["appointment_date"], previous["appointment_time"]),
            datetime.combine(previous["appointment_date"], previous["appointment_time"]) + timedelta(minutes=previous["duration"]),
            previous["service"], previous["staff_member"], previous["resource_ids"],
            "booking_changed", f"booking:{booking.id}:previous-slot",
        )
        waitlist_result = safe_process_released_slot(released, administrator=get_current_admin())
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception(
            "Erro ao guardar a edição da marcação %s",
            booking.id,
        )
        try:
            _update_outlook_event(
                booking,
                previous["salon"],
                previous["service"],
                previous["appointment_date"],
                previous["appointment_time"],
                previous["notes"],
            )
        except GraphError:
            current_app.logger.exception(
                "Falhou a reposição do evento Graph da marcação %s",
                booking.id,
            )
        errors.append(
            "Não foi possível guardar a alteração. Tente novamente."
        )
        return _booking_edit_form(
            booking,
            services,
            form_data,
            errors,
            return_to,
            outside_habitual_hours=outside_habitual_hours,
            outside_opening_hours=outside_opening_hours,
        )

    language = (
        booking.customer.preferred_language
        if booking.customer
        and booking.customer.preferred_language in ("pt", "en")
        else "pt"
    )
    email_sender = None
    if booking.client_email and consent_authorized(booking.customer,"email"):
        email_sender = lambda: send_booking_updated_email(
                recipient=booking.client_email,
                language=language,
                client_name=booking.client_name,
                salon_name=booking.salon.name,
                salon_address=booking.salon.address or "",
                salon_phone=booking.salon.phone or "",
                service_name=service.name(language),
                appointment_date=appointment_date,
                appointment_time=appointment_time,
                duration_minutes=booking.service_duration_minutes,
                price=float(booking.service_price),
            )

    notification = send_whatsapp_with_email_fallback(
        (lambda: send_booking_update_whatsapp(booking)) if consent_authorized(booking.customer,"whatsapp") else None,
        email_sender,
        context=f"alteração da marcação {booking.id}",
    )
    email_failed = (
        notification.email_attempted and not notification.email_sent
    )

    flash("Marcação alterada e sincronizada com o Outlook.", "success")
    if email_failed:
        flash(
            "A marcação foi alterada, mas não foi possível enviar o email "
            "ao cliente.",
            "warning",
        )

    return redirect(
        return_to
        or url_for("admin.booking_detail", booking_id=booking.id)
    )
