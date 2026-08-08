from flask import Blueprint, render_template, request, redirect, url_for, flash, session, jsonify, current_app, abort
from email.message import EmailMessage
import hashlib
import os
import re
import secrets
import smtplib
from sqlalchemy.exc import IntegrityError
from .app import db
from .graph import (
    GraphError,
    get_calendar_events,  # Compatibility seam for tests/extensions; never used for availability.
)
from .models.models import Customer, Salon, ServiceCategory, Service, Booking, StaffMember, StaffSalonAssignment, StaffServiceAssignment
from .staff_availability import choose_staff, salon_block_conflict, staff_service_duration, validate_staff_assignment
from .booking_workflow import create_booking
from .customer_service import normalize_phone
from .phone_numbers import country_for_phone, phone_country_choices
from .email_policy import is_test_email_address
from .public_contact import PUBLIC_CONTACT, salon_map_urls
from .waiting_list_service import accept_offer, create_entry
from .booking_cancellation import (
    audit as cancellation_audit, cancel_booking_by_token, cancellation_url,
    find_booking_by_token, rate_limited, token_state,
)
from .opening_hours_service import ONLINE_BOOKING, formatted_schedule, get_schedule_windows
from .models.models import SalonSchedulePeriod
from .availability_service import available_slots_for_date, find_nearest_available_slots, full_day_block_covering
from .block_intervals import full_day_last_inclusive_date
from .consent_policy import consent_choices, validate_booking_consents
from .communication_preferences import (
    available_channels, consume_rate_limit, find_preference_token,
    preference_states, save_preferences,
)
from datetime import datetime, date, time, timedelta
from zoneinfo import ZoneInfo

main = Blueprint("main", __name__)


@main.post("/api/validate-phone")
def validate_phone_public():
    phone = request.form.get("phone", "").strip()
    country = request.form.get("country", "PT")
    normalized = normalize_phone(phone, country)
    international = phone.startswith(("+", "00"))
    message = None
    if not normalized:
        message = (
            "O número não é válido para o país selecionado."
            if get_lang() == "pt" and not international else
            "The phone number is not valid for the selected country."
            if get_lang() == "en" and not international else
            "Introduza um número de telemóvel válido."
            if get_lang() == "pt" else "Enter a valid mobile phone number."
        )
    return {
        "valid": bool(normalized), "normalized": normalized or None,
        "region": country_for_phone(normalized) if normalized and international else None,
        "message": message,
    }

@main.route("/communication-preferences/<token>", methods=["GET", "POST"])
def communication_preferences(token):
    preference_token, state = find_preference_token(token)
    salon = Salon.query.first()
    if state != "valid":
        return render_template("communication_preferences.html", state=state, salon=salon), 410 if state == "expired" else 404
    if not consume_rate_limit(preference_token):
        return render_template("communication_preferences.html", state="rate_limited", salon=salon), 429
    customer = preference_token.customer
    language = customer.preferred_language if customer.preferred_language in ("pt", "en") else get_lang()
    channels = available_channels(customer)
    saved = False
    if request.method == "POST":
        save_preferences(
            preference_token,
            {"whatsapp": request.form.get("marketing_whatsapp") == "yes",
             "email": request.form.get("marketing_email") == "yes"},
            ip_address=request.remote_addr,
            user_agent=request.user_agent.string,
        )
        saved = True
    return render_template(
        "communication_preferences.html", state="valid", customer=customer,
        channels=channels, preferences=preference_states(customer), saved=saved,
        lang=language, token=token, salon=salon,
    )


@main.route("/booking/cancel/<token>", methods=["GET", "POST"])
def booking_cancel_public(token):
    if not current_app.config.get("BOOKING_CANCEL_ENABLED", False):
        return render_template("booking_cancel.html", state="disabled", salon=Salon.query.first()), 404
    ip = request.remote_addr
    if rate_limited(ip):
        cancellation_audit("booking_cancellation_rate_limited", "denied", ip=ip)
        db.session.commit()
        return render_template("booking_cancel.html", state="rate_limited", salon=Salon.query.first()), 429
    booking = find_booking_by_token(token)
    state = token_state(booking)
    if request.method == "GET":
        cancellation_audit(
            "booking_cancellation_viewed" if state == "valid" else
            "booking_cancellation_reused" if state == "used" else
            "booking_cancellation_expired" if state == "expired" else
            "booking_cancellation_invalid",
            "success" if state == "valid" else "denied", booking, ip,
        )
        db.session.commit()
        return render_template("booking_cancel.html", booking=booking if state == "valid" else None, state=state, token=token, salon=booking.salon if booking else Salon.query.first())
    try:
        result = cancel_booking_by_token(
            token, ip=ip, user_agent=request.user_agent.string)
    except GraphError:
        current_app.logger.exception("Falha Outlook no cancelamento público")
        return render_template("booking_cancel.html", booking=booking, state="outlook_error", token=token, salon=booking.salon if booking else Salon.query.first()), 503
    except ValueError as error:
        return render_template("booking_cancel.html", state=str(error), salon=booking.salon if booking else Salon.query.first()), 409
    return render_template("booking_cancel.html", booking=result.booking, state="cancelled", salon=result.booking.salon)


@main.route("/waiting-list", methods=["POST"])
def waiting_list_join():
    salon = get_selected_salon()
    service = db.session.get(Service, request.form.get("service_id", type=int))
    if not salon or not service or service.category.salon_id != salon.id:
        return ("Pedido inválido.", 400)
    try:
        today = datetime.now(ZoneInfo("Europe/Lisbon")).date()
        max_days = current_app.config.get("WAITING_LIST_MAX_DAYS", 30)
        maximum = today + timedelta(days=max_days)
        mode = request.form.get("date_preference", "single_date")
        if mode not in ("single_date", "date_range", "until_date", "weekdays"):
            raise ValueError("Preferência de data inválida.")
        start_date = datetime.strptime(request.form.get("preferred_date", ""), "%Y-%m-%d").date() if request.form.get("preferred_date") else today
        end_date = datetime.strptime(request.form.get("preferred_end_date", ""), "%Y-%m-%d").date() if request.form.get("preferred_end_date") else start_date
        if mode == "until_date": start_date, end_date = today, end_date
        if start_date < today or end_date < start_date or end_date > maximum:
            raise ValueError(f"Escolha datas entre hoje e os próximos {max_days} dias.")
        time_mode = request.form.get("time_preference", "any")
        time_ranges = {"any":(None,None),"morning":(time(9),time(13)),"afternoon":(time(13),time(19))}
        if time_mode == "custom":
            start_time = datetime.strptime(request.form.get("start_time", ""), "%H:%M").time()
            end_time = datetime.strptime(request.form.get("end_time", ""), "%H:%M").time()
            if start_time >= end_time or start_time.minute % 15 or end_time.minute % 15:
                raise ValueError("O intervalo deve usar quartos de hora e terminar depois de começar.")
        elif time_mode in time_ranges:
            start_time,end_time=time_ranges[time_mode]
        else: raise ValueError("Preferência de horário inválida.")
        days=[]
        valid_weekdays={row[0] for row in db.session.query(SalonSchedulePeriod.weekday).filter_by(
            salon_id=salon.id,schedule_type=ONLINE_BOOKING,is_active=True).distinct().all()}
        if mode == "weekdays":
            weekdays=sorted(set(request.form.getlist("weekdays",type=int)))
            if not weekdays or any(value not in range(7) for value in weekdays): raise ValueError("Escolha pelo menos um dia da semana.")
            if valid_weekdays and any(value not in valid_weekdays for value in weekdays):
                raise ValueError("Escolha apenas dias com marcações online disponíveis.")
            days=[{"preferred_date":None,"weekday":value} for value in weekdays]
        else:
            cursor=start_date
            while cursor<=end_date:
                days.append({"preferred_date":cursor,"weekday":cursor.weekday()});cursor+=timedelta(days=1)
        preferences=[{**item,"start_time":start_time,"end_time":end_time,"any_time":time_mode=="any"} for item in days]
        preferred_staff=None
        staff_id=request.form.get("preferred_staff_id",type=int)
        if salon.staff_selection_mode == "manual" and staff_id:
            preferred_staff=StaffMember.query.filter_by(id=staff_id,is_active=True).first()
            eligible=(preferred_staff and StaffSalonAssignment.query.filter_by(staff_member_id=staff_id,salon_id=salon.id,is_active=True).first() and StaffServiceAssignment.query.filter_by(staff_member_id=staff_id,service_id=service.id,is_active=True).first())
            if not eligible: raise ValueError("A funcionária escolhida não está disponível para este serviço.")
        if request.form.get("operational_acknowledgement") != "yes": raise ValueError("Confirme que a lista de espera não constitui uma marcação.")
        channels=set(request.form.getlist("contact_channels"))
        if not channels and request.form.get("contact_channel"):
            channels={request.form.get("contact_channel")}
        if not channels or not channels <= {"whatsapp","email"}:
            raise ValueError("Para podermos avisar quando surgir uma vaga, selecione pelo menos uma forma de contacto.")
        phone_country = request.form.get("phone_country", "PT")
        phone=normalize_phone(request.form.get("client_phone", ""), phone_country)
        email=request.form.get("client_email", "").strip()
        if "whatsapp" in channels and not phone: raise ValueError("O WhatsApp exige um telefone válido.")
        if "email" in channels and not (email and "@" in email and "." in email.rsplit("@",1)[-1]):
            raise ValueError("O email exige um endereço válido.")
        entry = create_entry(
            salon=salon, service=service, name=request.form.get("client_name", ""),
            phone=request.form.get("client_phone", ""), phone_country=phone_country,
            email=request.form.get("client_email", ""),
            language=get_lang(), contact_consent=request.form.get("contact_consent") == "yes",
            notes=request.form.get("notes", ""), preferences=preferences,
            preferred_staff=preferred_staff,valid_until=end_date,
            contact_channel="both" if len(channels)==2 else next(iter(channels)),preference_mode=mode,
            update_existing=request.form.get("duplicate_action") == "update",
        )
    except (ValueError, KeyError) as error:
        flash(str(error), "danger")
        return redirect(url_for("main.book", service_id=service.id))
    if getattr(entry,"was_duplicate",False):
        return render_template("waiting_list_confirmation.html",entry=entry,duplicate=True,salon=salon,lang=get_lang()),409
    return render_template("waiting_list_confirmation.html",entry=entry,duplicate=False,updated=getattr(entry,"was_updated",False),salon=salon,lang=get_lang())


@main.route("/waiting-list/accept/<token>", methods=["GET", "POST"])
def waiting_list_accept(token):
    if request.method == "GET":
        return render_template("waiting_list_accept.html", token=token)
    try:
        booking = accept_offer(token)
    except ValueError as error:
        return render_template("waiting_list_accept.html", error=str(error), token=token), 409
    return redirect(url_for("main.booking_success", public_token=getattr(booking, "public_booking_token", "")))


def get_booking_windows(salon_slug, appointment_date):
    """Períodos configurados para marcações online."""
    salon = Salon.query.filter_by(slug=salon_slug, is_active=True).first()
    if salon is None or not salon.online_booking_enabled:
        return []
    return get_schedule_windows(salon, appointment_date, ONLINE_BOOKING)


def get_lang():
    return session.get("lang", "pt")


def get_selected_salon():
    slug = session.get("salon_slug")

    if not slug:
        return None

    return Salon.query.filter_by(slug=slug, is_active=True).first()


def send_feedback_email(
    rating,
    comment,
    salon_name,
    language,
    submitted_at,
    remote_addr,
    user_agent,
):
    mail_server = os.environ.get("MAIL_SERVER")
    mail_port = int(os.environ.get("MAIL_PORT", "587"))
    mail_username = os.environ.get("MAIL_USERNAME")
    mail_password = os.environ.get("MAIL_PASSWORD")
    mail_use_tls = os.environ.get("MAIL_USE_TLS", "true").lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    recipient = os.environ.get("FEEDBACK_RECIPIENT")

    if not all([
        mail_server,
        mail_username,
        mail_password,
        recipient,
    ]):
        raise RuntimeError("Website feedback email settings are incomplete.")

    message = EmailMessage()
    message["Subject"] = "⭐ Nova avaliação do website Mademoiselle"
    message["From"] = mail_username
    message["To"] = recipient
    message.set_content(
        "\n".join([
            "New Mademoiselle website feedback",
            "",
            f"Rating: {rating}/5",
            f"Comment: {comment or 'No comment provided'}",
            f"Salon: {salon_name or 'Not selected'}",
            f"Language: {language}",
            f"Submitted at: {submitted_at.isoformat()}",
            f"IP address: {remote_addr or 'Unavailable'}",
            f"User agent: {user_agent or 'Unavailable'}",
        ])
    )

    with smtplib.SMTP(mail_server, mail_port, timeout=10) as smtp:
        smtp.ehlo()

        if mail_use_tls:
            smtp.starttls()
            smtp.ehlo()

        smtp.login(mail_username, mail_password)
        smtp.send_message(message)


@main.route("/website-feedback", methods=["POST"])
def website_feedback():
    language = request.form.get("language", "").strip()

    if language not in ["pt", "en"]:
        language = get_lang()

    rating = request.form.get("rating", type=int)
    comment = request.form.get("comment", "").strip()
    salon = get_selected_salon()
    submitted_at = datetime.now(ZoneInfo("Europe/Lisbon"))

    if rating not in range(1, 6):
        return jsonify({
            "success": False,
            "message": (
                "Selecione uma avaliação de 1 a 5."
                if language == "pt"
                else "Please select a rating from 1 to 5."
            ),
        }), 400

    try:
        send_feedback_email(
            rating=rating,
            comment=comment,
            salon_name=salon.name if salon else None,
            language=language,
            submitted_at=submitted_at,
            remote_addr=request.remote_addr,
            user_agent=request.user_agent.string,
        )
    except Exception as error:
        print("Erro ao enviar feedback do website:", error)

        return jsonify({
            "success": False,
            "message": (
                "Não foi possível enviar a sua avaliação. Tente novamente."
                if language == "pt"
                else "We could not send your feedback. Please try again."
            ),
        }), 502

    return jsonify({
        "success": True,
        "message": (
            "Obrigada pela sua opinião!"
            if language == "pt"
            else "Thank you for your feedback!"
        ),
    })


@main.route("/set-lang/<lang>")
def set_lang(lang):
    if lang in ["pt", "en"]:
        session["lang"] = lang
    return redirect(request.referrer or url_for("main.index"))


@main.route("/set-salon/<slug>")
def set_salon(slug):
    salon = Salon.query.filter_by(slug=slug, is_active=True).first_or_404()
    session["salon_slug"] = salon.slug

    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return jsonify({"success": True, "salon_slug": salon.slug})

    next_page = request.args.get("next")

    if next_page and next_page.startswith("/"):
        return redirect(next_page)

    return redirect(url_for("main.index"))

@main.route("/welcome", methods=["GET", "POST"])
def welcome():
    salons = Salon.query.filter_by(is_active=True).order_by(Salon.name).all()

    if request.method == "POST":
        lang = request.form.get("lang")
        salon_slug = request.form.get("salon_slug")

        if lang not in ["pt", "en"]:
            flash("Please select a language.", "danger")
            return render_template(
                "welcome.html",
                salons=salons,
                lang="pt",
            )

        salon = Salon.query.filter_by(slug=salon_slug, is_active=True).first()

        if not salon:
            flash(
                "Selecione uma localização válida."
                if lang == "pt"
                else "Please select a valid location.",
                "danger",
            )

            return render_template(
                "welcome.html",
                salons=salons,
                lang=lang,
            )

        session["lang"] = lang
        session["salon_slug"] = salon.slug

        return redirect(url_for("main.index"))

    return render_template(
        "welcome.html",
        salons=salons,
        lang=session.get("lang", "pt"),
    )

@main.route("/")
def index():
    salon = get_selected_salon()
    lang = session.get("lang")

    if not salon or lang not in ["pt", "en"]:
        return redirect(url_for("main.welcome"))

    salons = Salon.query.filter_by(is_active=True).order_by(Salon.name).all()

    categories = (
        ServiceCategory.query
        .filter_by(salon_id=salon.id, is_active=True)
        .order_by(ServiceCategory.display_order, ServiceCategory.id)
        .all()
    )

    return render_template(
        "index.html",
        salons=salons,
        salon=salon,
        categories=categories,
        lang=lang,
    )


@main.route("/services")
def services():
    salon = get_selected_salon()

    if not salon:
        return redirect(
            url_for(
                "main.welcome",
                next=request.path
            )
        )

    salons = Salon.query.filter_by(is_active=True).order_by(Salon.name).all()

    categories = (
        ServiceCategory.query
        .filter_by(salon_id=salon.id, is_active=True)
        .order_by(ServiceCategory.display_order, ServiceCategory.id)
        .all()
    )

    return render_template(
        "services.html",
        salons=salons,
        salon=salon,
        categories=categories,
        lang=get_lang(),
    )

@main.route("/book", methods=["GET", "POST"])
def book():

    salon = get_selected_salon()

    if not salon:
        return redirect(
            url_for(
                "main.welcome",
                next=request.path
            )
        )

    submission_token = (
        request.form.get("submission_token", "").strip() or secrets.token_urlsafe(32)
        if request.method == "POST"
        else secrets.token_urlsafe(32)
    )
    if not re.fullmatch(r"[A-Za-z0-9_-]{40,80}", submission_token):
        abort(400)
    if request.method == "POST":
        token_hash = hashlib.sha256(submission_token.encode()).hexdigest()
        existing_submission = Booking.query.filter_by(submission_token_hash=token_hash).first()
        if existing_submission is not None:
            if existing_submission.salon_id != salon.id:
                abort(404)
            return redirect(url_for("main.booking_success", public_token=submission_token))

    categories = (
        ServiceCategory.query
        .filter_by(salon_id=salon.id, is_active=True)
        .order_by(ServiceCategory.display_order, ServiceCategory.id)
        .all()
    )

    service_id = request.args.get("service_id", type=int)

    selected_service = None

    if service_id:
        selected_service = (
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

    if request.method == "POST":

        client_name = request.form.get("client_name", "").strip()
        client_email = request.form.get("client_email", "").strip()
        if client_email and is_test_email_address(client_email) and not current_app.config.get("TESTING"):
            flash(
                "Aviso: este é um endereço de email de teste; não será enviado qualquer email."
                if get_lang() == "pt"
                else "Warning: this is a test email address; no email will be sent.",
                "warning",
            )
        client_phone = request.form.get("client_phone", "").strip()
        phone_country = request.form.get("phone_country", "PT")
        normalized_phone = normalize_phone(client_phone, phone_country)

        service_id = request.form.get("service_id", type=int)

        appt_date_str = request.form.get("appointment_date", "").strip()
        appt_time_str = request.form.get("appointment_time", "").strip()

        notes = request.form.get("notes", "").strip()
        lang = get_lang()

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

        errors = []

        if not client_name:
            errors.append("Name is required.")

        if not client_phone:
            errors.append("Phone is required.")
        elif not normalized_phone:
            errors.append(
                ("O número não é válido para o país selecionado."
                 if not client_phone.startswith(("+", "00"))
                 else "Introduza um número de telemóvel válido.")
                if lang == "pt"
                else ("The phone number is not valid for the selected country."
                      if not client_phone.startswith(("+", "00"))
                      else "Enter a valid mobile phone number.")
            )

        email_valid=bool(client_email and "@" in client_email and "." in client_email.rsplit("@",1)[-1])
        marketing_enabled=request.form.get("marketing_consent")=="yes"
        marketing_channels=set(request.form.getlist("marketing_channels")) if marketing_enabled else set()
        if marketing_enabled and not marketing_channels:
            if normalized_phone and not email_valid: marketing_channels={"whatsapp"}
            elif email_valid and not normalized_phone: marketing_channels={"email"}
        booking_consent_choices={
            "whatsapp":"granted",
            "email":"granted" if email_valid else "denied",
            "marketing_whatsapp":"granted" if "whatsapp" in marketing_channels else "denied",
            "marketing_email":"granted" if "email" in marketing_channels else "denied",
            # Follow-up, including a review request, is part of operational contact.
            "review":"granted",
        }
        operational_channels = None
        if request.form.get("booking_consent_form_present") == "yes" and normalized_phone:
            # A public phone/email match is not authenticated identity.
            consent_errors, effective = validate_booking_consents(None, booking_consent_choices,
                phone=normalized_phone, email=client_email, allow_unchanged=False)
            errors.extend(consent_errors)
            operational_channels = {"whatsapp": effective.get("whatsapp",False), "email": effective.get("email",False)}

        if not service:
            errors.append(
                "Selecione um serviço válido e ativo."
                if lang == "pt"
                else "Please select a valid, active service."
            )

        if not appt_date_str:
            errors.append("Please select a date.")

        if not appt_time_str:
            errors.append("Please select a time.")

        appt_date = None
        appt_time = None

        if appt_date_str:
            try:
                appt_date = datetime.strptime(
                    appt_date_str,
                    "%Y-%m-%d"
                ).date()

                if appt_date < date.today():
                    errors.append("Please select a future date.")

            except ValueError:
                errors.append("Invalid date format.")

        if appt_time_str:
            try:
                appt_time = datetime.strptime(
                    appt_time_str,
                    "%H:%M"
                ).time()

            except ValueError:
                errors.append("Invalid time format.")

        if errors:

            for err in errors:
                flash(err, "danger")

            return render_template(
                "book.html",
                salon=salon,
                salons=Salon.query.filter_by(is_active=True).order_by(Salon.name).all(),
                categories=categories,
                selected_service=service,
                lang=get_lang(),
                form_data=request.form,
                today=date.today().isoformat(),
                staff_members=StaffMember.query.filter_by(is_active=True).order_by(StaffMember.name).all(),
                phone_countries=phone_country_choices(get_lang()),
                submission_token=submission_token,
            )

        slot_start = datetime.combine(appt_date, appt_time)
        staff_member = None
        if salon.staff_selection_mode == "manual":
            selected_staff_id = request.form.get("staff_member_id", type=int)
            staff_member = db.session.get(StaffMember, selected_staff_id) if selected_staff_id else None
            if staff_member is None:
                errors.append("Selecione uma funcionária." if lang == "pt" else "Please select a staff member.")
        elif salon.staff_selection_mode in ("automatic", "no_preference"):
            staff_member = choose_staff(salon, service, slot_start)
            if staff_member is None:
                errors.append("Nenhuma funcionária está disponível." if lang == "pt" else "No staff member is available.")
        if staff_member:
            errors.extend(validate_staff_assignment(staff_member, salon, service, slot_start))
        duration = staff_service_duration(staff_member, service) if staff_member else service.duration_minutes
        slot_end = slot_start + timedelta(minutes=duration)
        if salon_block_conflict(salon, slot_start, slot_end):
            errors.append("O salão possui um bloqueio neste período." if lang == "pt" else "The salon is blocked during this period.")

        booking_windows = get_booking_windows(
            salon.slug,
            appt_date,
        )

        now_lisbon = datetime.now(
            ZoneInfo("Europe/Lisbon")
        ).replace(tzinfo=None)

        fits_booking_window = any(
            slot_start >= window_start
            and slot_end <= window_end
            for window_start, window_end in booking_windows
        )

        if not booking_windows:
            errors.append(
                "Não existem marcações online disponíveis neste salão neste dia."
                if lang == "pt"
                else "Online bookings are not available at this salon on this day."
            )
        elif not fits_booking_window:
            errors.append(
                "O horário escolhido não está disponível para marcações online neste salão."
                if lang == "pt"
                else "The selected time is not available for online bookings at this salon."
            )

        if appt_time.minute % 15 != 0 or appt_time.second:
            errors.append(
                "Escolha um horário em intervalos de 15 minutos."
                if lang == "pt"
                else "Please choose a time aligned to a 15-minute interval."
            )

        if slot_start < now_lisbon + timedelta(hours=2):
            errors.append(
                "A marcação deve ser feita com pelo menos 2 horas de antecedência."
                if lang == "pt"
                else "Bookings require at least 2 hours' notice."
            )

        # Serialize submissions for this salon on databases that support
        # SELECT FOR UPDATE, then recheck conflicts before committing.
        Salon.query.filter_by(
            id=salon.id
        ).with_for_update().one()

        existing_bookings = (
            Booking.query
            .filter(
                Booking.salon_id == salon.id,
                Booking.appointment_date == appt_date,
                Booking.status.notin_(["cancelled", "rejected"]),
            )
            .all()
        )

        for existing_booking in existing_bookings:
            existing_start = datetime.combine(
                appt_date,
                existing_booking.appointment_time,
            )
            existing_end = existing_start + timedelta(
                minutes=existing_booking.service_duration_minutes
            )

            if slot_start < existing_end and slot_end > existing_start:
                errors.append(
                    "Este horário já não está disponível. Escolha outro horário."
                    if lang == "pt"
                    else "This time is no longer available. Please choose another time."
                )
                break

        if errors:
            db.session.rollback()

            for err in errors:
                flash(err, "danger")

            return render_template(
                "book.html",
                salon=salon,
                salons=Salon.query.filter_by(is_active=True).order_by(Salon.name).all(),
                categories=categories,
                selected_service=service,
                lang=lang,
                form_data=request.form,
                today=date.today().isoformat(),
                staff_members=StaffMember.query.filter_by(is_active=True).order_by(StaffMember.name).all(),
                phone_countries=phone_country_choices(lang),
                submission_token=submission_token,
            )

        try:
            creation = create_booking(
                salon=salon, service=service, client_name=client_name,
                client_email=client_email, client_phone=client_phone,
                phone_country=phone_country, language=lang,
                appointment_date=appt_date, appointment_time=appt_time,
                notes=notes, staff_member=staff_member,
                consent_choices=booking_consent_choices if request.form.get("booking_consent_form_present") == "yes" else None,
                consent_source="website", operational_channels=operational_channels,
                submission_token=submission_token,
            )
        except IntegrityError:
            db.session.rollback()
            existing_submission = Booking.query.filter_by(
                submission_token_hash=hashlib.sha256(submission_token.encode()).hexdigest()
            ).first()
            if existing_submission is None:
                raise
            from .admin_booking_notifications import notify_admin_new_booking_safely
            notify_admin_new_booking_safely(existing_submission)
            return redirect(url_for("main.booking_success", public_token=submission_token))
        booking = creation.booking
        from .admin_booking_notifications import notify_admin_new_booking_safely
        notify_admin_new_booking_safely(booking)
        if not creation.outlook_synced:
            flash(
                "A marcação foi registada, mas a sincronização com o calendário ficou pendente."
                if lang == "pt"
                else "The booking was registered, but calendar synchronisation is pending.",
                "warning",
            )

        flash(
            "A sua marcação foi confirmada com sucesso!",
            "success",
        )

        return redirect(
            url_for(
                "main.booking_success",
                public_token=creation.cancellation_token,
            )
        )

    return render_template(
        "book.html",
        salon=salon,
            salons=Salon.query.filter_by(is_active=True).order_by(Salon.name).all(),
        categories=categories,
        selected_service=selected_service,
        lang=get_lang(),
        form_data={},
        today=date.today().isoformat(),
        staff_members=StaffMember.query.filter_by(is_active=True).order_by(StaffMember.name).all(),
        phone_countries=phone_country_choices(get_lang()),
        submission_token=submission_token,
    )


@main.route("/booking-success/<public_token>")
def booking_success(public_token):

    salon = get_selected_salon()

    if not salon:
        return redirect(url_for("main.welcome"))

    booking = find_booking_by_token(public_token)
    if booking is None or booking.salon_id != salon.id:
        abort(404)
    public_cancel_url = None
    if current_app.config.get("BOOKING_CANCEL_ENABLED", False):
        public_cancel_url = cancellation_url(public_token)
    return render_template(
        "booking_success.html",
        booking=booking,
        cancellation_url=public_cancel_url,
        salon=salon,
        lang=get_lang()
    )


@main.route("/api/services")
def api_services():

    salon = get_selected_salon()

    if not salon:
        return jsonify([])
    
    lang = get_lang()

    categories = (
        ServiceCategory.query
        .filter_by(salon_id=salon.id, is_active=True)
        .order_by(ServiceCategory.display_order, ServiceCategory.id)
        .all()
    )

    result = []

    for cat in categories:

        result.append({

            "id": cat.id,

            "name": cat.name(lang),

            "services": [

                {

                    "id": s.id,

                    "name": s.name(lang),

                    "description": s.description(lang),

                    "duration_minutes": s.duration_minutes,

                    "price": s.price,

                }

                for s in cat.services

                if s.active

            ],

        })

    return jsonify(result)


@main.route("/api/available-times")
def api_available_times():
    salon = get_selected_salon()

    # Obriga o cliente a escolher uma localização
    if not salon:
        return jsonify([])

    date_str = request.args.get("date")
    service_id = request.args.get("service_id", type=int)

    if not date_str or not service_id:
        return jsonify([])

    try:
        appt_date = datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError:
        return jsonify([])

    # Não permitir datas anteriores
    if appt_date < date.today():
        return jsonify([])

    # Confirma que o serviço pertence à localização escolhida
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

    if not service:
        return jsonify([])

    # Closed days need no external calendar lookup and remain deterministic.
    if not get_schedule_windows(salon, appt_date, ONLINE_BOOKING):
        return jsonify([])

    staff=db.session.get(StaffMember,request.args.get("staff_id",type=int)) if request.args.get("staff_id",type=int) else None
    return jsonify(available_slots_for_date(salon,service,appt_date,staff_member=staff))


@main.route("/api/nearest-available-times")
def api_nearest_available_times():
    salon=get_selected_salon();service_id=request.args.get("service_id",type=int)
    try:selected_date=datetime.strptime(request.args.get("date",""),"%Y-%m-%d").date()
    except ValueError:return jsonify({"error":"invalid_request"}),400
    if not salon:return jsonify({"error":"invalid_request"}),400
    service=Service.query.join(ServiceCategory).filter(Service.id==service_id,
        ServiceCategory.salon_id==salon.id,
        ServiceCategory.is_active.is_(True),Service.active.is_(True)).first()
    if not salon or not service or selected_date<date.today():return jsonify({"error":"invalid_request"}),400
    staff=db.session.get(StaffMember,request.args.get("staff_id",type=int)) if request.args.get("staff_id",type=int) else None
    block=full_day_block_covering(salon,selected_date)
    start_after=block.ends_at.date() if block else None
    alternatives=find_nearest_available_slots(salon,service,[selected_date],staff_member=staff,
        start_after=start_after,max_days=current_app.config["BOOKING_ALTERNATIVE_SEARCH_DAYS"],
        max_results=current_app.config["BOOKING_ALTERNATIVE_MAX_RESULTS"],
        min_gap_minutes=current_app.config["BOOKING_ALTERNATIVE_MIN_GAP_MINUTES"])
    first_date=datetime.strptime(alternatives[0]["date"],"%Y-%m-%d").date() if alternatives else None
    baseline=full_day_last_inclusive_date(block.starts_at,block.ends_at) if block else selected_date
    nearby=bool(first_date and (first_date-baseline).days<=current_app.config["WAITING_LIST_NEARBY_DAYS_THRESHOLD"])
    valid_weekdays=[row[0] for row in db.session.query(SalonSchedulePeriod.weekday).filter_by(
        salon_id=salon.id,schedule_type=ONLINE_BOOKING,is_active=True).distinct().order_by(SalonSchedulePeriod.weekday).all()]
    return jsonify({"alternatives":alternatives,"blocked":bool(block),
        "blocked_until":baseline.isoformat() if block else None,
        "waitlist_min_date":block.ends_at.date().isoformat() if block else selected_date.isoformat(),
        "nearby":nearby,"valid_weekdays":valid_weekdays})


@main.route("/contact")
def contact():
    salon = get_selected_salon()

    if not salon:
        return redirect(url_for("main.welcome"))

    language = get_lang()
    salons = Salon.query.filter_by(is_active=True).order_by(Salon.name).all()
    contact_salons = {
        item.slug: {
            "name": item.name,
            "address": item.address or "",
            "phone": item.phone or "",
            "email": PUBLIC_CONTACT["email"],
            "hours": [
                f"{day_name}: {periods}"
                for day_name, periods in formatted_schedule(item, language=language)
            ],
            **salon_map_urls(item),
        }
        for item in salons
    }
    return render_template(
        "contact.html",
        salon=salon,
        salons=salons,
        contact_salons=contact_salons,
        lang=language,
    )


@main.route("/privacidade")
def privacy():
    return render_template("privacy.html",salon=get_selected_salon(),lang=get_lang())
