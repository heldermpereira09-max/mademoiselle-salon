import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import click
import requests
from flask import current_app, has_app_context
from .phone_numbers import normalize_phone
from flask.cli import with_appcontext


WHATSAPP_GRAPH_BASE_URL = "https://graph.facebook.com"
WHATSAPP_REQUEST_TIMEOUT = 20
ENABLED_VALUES = {"1", "true", "yes", "on"}
LISBON_TZ = ZoneInfo("Europe/Lisbon")


@dataclass(frozen=True)
class WhatsAppResult:
    status: str
    sent: bool = False
    skipped: bool = False
    http_status: int | None = None
    message_id: str | None = None
    error: str | None = None

    @classmethod
    def disabled(cls):
        return cls(status="disabled", skipped=True)

    @classmethod
    def ignored(cls, reason):
        return cls(status="ignored", skipped=True, error=reason)

    @classmethod
    def failure(cls, reason, http_status=None):
        return cls(
            status="failed",
            http_status=http_status,
            error=reason,
        )

    @classmethod
    def success(cls, http_status, message_id=None):
        return cls(
            status="sent",
            sent=True,
            http_status=http_status,
            message_id=message_id,
        )


@dataclass(frozen=True)
class WhatsAppReminderStats:
    found: int = 0
    sent: int = 0
    ignored: int = 0
    failed: int = 0


@dataclass(frozen=True)
class NotificationResult:
    whatsapp: WhatsAppResult
    email_attempted: bool = False
    email_sent: bool = False
    email_status: str | None = None
    email_error: str | None = None


def _logger():
    if has_app_context():
        return current_app.logger
    return logging.getLogger(__name__)


def whatsapp_enabled():
    return os.environ.get("WHATSAPP_ENABLED", "false").strip().lower() in (
        ENABLED_VALUES
    )


def normalize_whatsapp_number(value):
    """Normaliza um telefone para algarismos em formato internacional."""
    normalized = normalize_phone(value)
    return normalized.lstrip("+") if normalized else None


def _masked_number(number):
    return f"***{number[-4:]}" if number and len(number) >= 4 else "***"


def _api_settings():
    values = {
        "access_token": os.environ.get("WHATSAPP_ACCESS_TOKEN", "").strip(),
        "phone_number_id": os.environ.get(
            "WHATSAPP_PHONE_NUMBER_ID", ""
        ).strip(),
        "api_version": os.environ.get(
            "WHATSAPP_API_VERSION", "v25.0"
        ).strip(),
    }
    required = {
        "access_token": "WHATSAPP_ACCESS_TOKEN",
        "phone_number_id": "WHATSAPP_PHONE_NUMBER_ID",
    }
    missing = [env_name for key, env_name in required.items() if not values[key]]
    if missing:
        return None, "Configuração WhatsApp incompleta: " + ", ".join(
            missing
        )

    if not re.fullmatch(r"v\d+\.\d+", values["api_version"]):
        return None, "WHATSAPP_API_VERSION inválida."

    return values, None


def send_template_message(
    recipient,
    template_name,
    language_code,
    body_parameters=None,
):
    if not whatsapp_enabled():
        return WhatsAppResult.disabled()

    number = normalize_whatsapp_number(recipient)
    if number is None:
        _logger().warning("Envio WhatsApp ignorado: número inválido.")
        return WhatsAppResult.failure("Número de telefone inválido.")

    if not template_name or not language_code:
        return WhatsAppResult.failure(
            "Nome e idioma do template são obrigatórios."
        )

    settings, configuration_error = _api_settings()
    if configuration_error:
        _logger().warning(configuration_error)
        return WhatsAppResult.failure(configuration_error)

    url = (
        f"{WHATSAPP_GRAPH_BASE_URL}/{settings['api_version']}/"
        f"{settings['phone_number_id']}/messages"
    )
    payload = {
        "messaging_product": "whatsapp",
        "to": number,
        "type": "template",
        "template": {
            "name": template_name,
            "language": {"code": language_code},
        },
    }
    if body_parameters:
        payload["template"]["components"] = [
            {
                "type": "body",
                "parameters": [
                    {"type": "text", "text": str(parameter)}
                    for parameter in body_parameters
                ],
            }
        ]

    headers = {
        "Authorization": f"Bearer {settings['access_token']}",
        "Content-Type": "application/json",
    }

    try:
        response = requests.post(
            url,
            headers=headers,
            json=payload,
            timeout=WHATSAPP_REQUEST_TIMEOUT,
        )
    except requests.Timeout:
        _logger().exception(
            "Timeout no envio WhatsApp para %s", _masked_number(number)
        )
        return WhatsAppResult.failure("Timeout ao contactar o WhatsApp.")
    except requests.ConnectionError:
        _logger().exception(
            "Erro de ligação WhatsApp para %s", _masked_number(number)
        )
        return WhatsAppResult.failure(
            "Erro de ligação ao contactar o WhatsApp."
        )
    except requests.RequestException:
        _logger().exception(
            "Erro de rede WhatsApp para %s", _masked_number(number)
        )
        return WhatsAppResult.failure("Erro de rede no envio WhatsApp.")

    if not response.ok:
        _logger().warning(
            "WhatsApp recusou mensagem para %s com HTTP %s",
            _masked_number(number),
            response.status_code,
        )
        return WhatsAppResult.failure(
            "A WhatsApp Cloud API recusou a mensagem.",
            http_status=response.status_code,
        )

    try:
        data = response.json()
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    messages = data.get("messages") or []
    message_id = messages[0].get("id") if messages else None
    return WhatsAppResult.success(response.status_code, message_id)


def send_whatsapp_test_message():
    if not whatsapp_enabled():
        return WhatsAppResult.disabled()

    recipient = os.environ.get("WHATSAPP_TEST_RECIPIENT", "").strip()
    if not recipient:
        return WhatsAppResult.failure(
            "Configuração WhatsApp incompleta: WHATSAPP_TEST_RECIPIENT"
        )

    return send_template_message(
        recipient=recipient,
        template_name=os.environ.get(
            "WHATSAPP_TEST_TEMPLATE_NAME", "hello_world"
        ).strip(),
        language_code=os.environ.get(
            "WHATSAPP_TEST_TEMPLATE_LANGUAGE", "en_US"
        ).strip(),
    )


def _booking_language(booking):
    if (
        booking.customer
        and booking.customer.preferred_language in ("pt", "en")
    ):
        return booking.customer.preferred_language
    return "pt"


def _send_booking_template(booking, template_kind):
    if not whatsapp_enabled():
        return WhatsAppResult.disabled()

    language = _booking_language(booking)
    variable = (
        f"WHATSAPP_BOOKING_{template_kind.upper()}_TEMPLATE_"
        f"{language.upper()}"
    )
    cancellation_url = getattr(booking, "public_cancellation_url", None)
    preferences_url = getattr(booking, "public_communication_preferences_url", None)
    if template_kind == "confirmation" and cancellation_url:
        enhanced = f"WHATSAPP_BOOKING_CONFIRMATION_WITH_CANCEL_TEMPLATE_{language.upper()}"
        if os.environ.get(enhanced, "").strip():
            variable = enhanced
    if template_kind == "confirmation" and preferences_url:
        enhanced = f"WHATSAPP_BOOKING_CONFIRMATION_WITH_PREFERENCES_TEMPLATE_{language.upper()}"
        if cancellation_url:
            combined = f"WHATSAPP_BOOKING_CONFIRMATION_WITH_CANCEL_AND_PREFERENCES_TEMPLATE_{language.upper()}"
            if os.environ.get(combined, "").strip():
                variable = combined
            elif os.environ.get(enhanced, "").strip():
                variable = enhanced
        elif os.environ.get(enhanced, "").strip():
            variable = enhanced
    template_name = os.environ.get(variable, "").strip()
    if not template_name:
        _logger().warning(
            "Envio WhatsApp ignorado: template %s não configurado.",
            variable,
        )
        return WhatsAppResult.ignored(
            f"Template não configurado: {variable}"
        )

    appointment = datetime.combine(
        booking.appointment_date,
        booking.appointment_time,
        tzinfo=LISBON_TZ,
    )
    common_parameters = {
        "client_name": booking.client_name,
        "salon_name": booking.salon.name,
        "service_name": booking.service.name(language),
        "date": appointment.strftime("%d/%m/%Y"),
        "time": appointment.strftime("%H:%M"),
    }
    if template_kind in ("confirmation", "reminder"):
        body_parameters = [
            common_parameters["client_name"],
            common_parameters["salon_name"],
            common_parameters["service_name"],
            common_parameters["date"],
            common_parameters["time"],
        ]
        if template_kind == "confirmation" and cancellation_url and "WITH_CANCEL" in variable:
            body_parameters.append(cancellation_url)
        if template_kind == "confirmation" and preferences_url and "PREFERENCES" in variable:
            body_parameters.append(preferences_url)
    else:
        # Preserve the parameter order of the existing update templates.
        body_parameters = [
            common_parameters["client_name"],
            common_parameters["service_name"],
            common_parameters["date"],
            common_parameters["time"],
            common_parameters["salon_name"],
        ]

    return send_template_message(
        recipient=booking.client_phone,
        template_name=template_name,
        language_code="pt_PT" if language == "pt" else "en_US",
        body_parameters=body_parameters,
    )


def _send_booking_template_safely(booking, template_kind):
    try:
        return _send_booking_template(booking, template_kind)
    except Exception:
        _logger().exception(
            "Falha inesperada no envio WhatsApp da marcação %s",
            getattr(booking, "id", None),
        )
        return WhatsAppResult.failure("Falha inesperada no envio WhatsApp.")


def send_booking_confirmation_whatsapp(booking):
    return _send_booking_template_safely(booking, "confirmation")


def send_booking_update_whatsapp(booking):
    return _send_booking_template_safely(booking, "update")


def send_booking_reminder_whatsapp(booking):
    return _send_booking_template_safely(booking, "reminder")


def send_waiting_list_offer_whatsapp(offer, accept_url):
    """Envia uma oferta usando a infraestrutura e payload de templates existente."""
    if not current_app.config.get("WAITING_LIST_WHATSAPP_ENABLED", False):
        return WhatsAppResult.disabled()
    language = offer.entry.language if offer.entry.language in ("pt", "en") else "pt"
    salon_code = re.sub(r"[^A-Z0-9]+", "_", offer.salon.slug.upper()).strip("_")
    specific = f"WHATSAPP_WAITING_LIST_OFFER_{salon_code}_TEMPLATE_{language.upper()}"
    general = f"WHATSAPP_WAITING_LIST_OFFER_TEMPLATE_{language.upper()}"
    template_name = os.environ.get(specific, "").strip() or os.environ.get(general, "").strip()
    if not template_name:
        return WhatsAppResult.ignored(f"Template não configurado: {specific} ou {general}")
    return send_template_message(
        recipient=offer.entry.client_phone,
        template_name=template_name,
        language_code="pt_PT" if language == "pt" else "en_US",
        body_parameters=[
            offer.entry.client_name,
            offer.entry.service.name(language),
            offer.starts_at.strftime("%d/%m/%Y"),
            offer.starts_at.strftime("%H:%M"),
            offer.salon.name,
            accept_url,
        ],
    )


def send_waiting_list_expired_whatsapp(entry):
    if not current_app.config.get("WAITING_LIST_WHATSAPP_ENABLED", False):
        return WhatsAppResult.disabled()
    language = entry.language if entry.language in ("pt", "en") else "pt"
    template_name = os.environ.get(f"WHATSAPP_WAITING_LIST_EXPIRED_TEMPLATE_{language.upper()}", "").strip()
    if not template_name:
        return WhatsAppResult.ignored("Template de expiração da Lista de Espera não configurado.")
    return send_template_message(entry.client_phone, template_name,
        "pt_PT" if language == "pt" else "en_US", [entry.client_name])


def send_booking_cancellation_whatsapp(booking):
    language = _booking_language(booking)
    salon_code = re.sub(r"[^A-Z0-9]+", "_", booking.salon.slug.upper()).strip("_")
    specific = f"WHATSAPP_BOOKING_CANCELLATION_{salon_code}_TEMPLATE_{language.upper()}"
    general = f"WHATSAPP_BOOKING_CANCELLATION_TEMPLATE_{language.upper()}"
    template_name = os.environ.get(specific, "").strip() or os.environ.get(general, "").strip()
    if not template_name:
        return WhatsAppResult.ignored(f"Template não configurado: {specific} ou {general}")
    appointment = booking.appointment_datetime
    return send_template_message(
        recipient=booking.client_phone, template_name=template_name,
        language_code="pt_PT" if language == "pt" else "en_US",
        body_parameters=[booking.client_name, booking.service.name(language),
                         appointment.strftime("%d/%m/%Y"), appointment.strftime("%H:%M"),
                         booking.salon.name],
    )


def send_admin_new_booking_whatsapp(booking, *, recipient, template_name, detail_url=None):
    """Send the dedicated operational template to the configured administrator."""
    if not recipient:
        return WhatsAppResult.ignored("Destinatário interno WhatsApp não configurado.")
    if not template_name:
        return WhatsAppResult.ignored("Template interno de nova marcação não configurado.")
    return send_template_message(
        recipient=recipient,
        template_name=template_name,
        language_code="pt_PT",
        body_parameters=[
            booking.client_name,
            booking.service.name_pt,
            booking.salon.name,
            booking.appointment_date.strftime("%d/%m/%Y"),
            booking.appointment_time.strftime("%H:%M"),
            booking.staff_member.name if booking.staff_member else "Sem preferência",
            booking.client_phone,
            booking.client_email or "—",
            detail_url or "—",
        ],
    )


def send_whatsapp_with_email_fallback(
    whatsapp_sender,
    email_sender=None,
    *,
    context="notificação",
):
    try:
        whatsapp_result = whatsapp_sender() if whatsapp_sender else WhatsAppResult.ignored("Canal WhatsApp não autorizado.")
    except Exception:
        current_app.logger.exception(
            "Falha inesperada no WhatsApp durante %s", context
        )
        whatsapp_result = WhatsAppResult.failure(
            "Falha inesperada no envio WhatsApp."
        )

    if whatsapp_result.sent:
        return NotificationResult(whatsapp=whatsapp_result)

    if whatsapp_result.status == "failed":
        current_app.logger.warning(
            "WhatsApp não enviado durante %s; será tentado o fallback",
            context,
        )

    if email_sender is None:
        return NotificationResult(whatsapp=whatsapp_result)

    try:
        email_result = email_sender()
        email_sent = bool(email_result)
        return NotificationResult(
            whatsapp=whatsapp_result,
            email_attempted=True,
            email_sent=email_sent,
            email_status=getattr(
                email_result, "status", "sent" if email_sent else "failed"
            ),
            email_error=getattr(email_result, "error", None),
        )
    except Exception:
        current_app.logger.exception(
            "Falha no email de fallback durante %s", context
        )
        return NotificationResult(
            whatsapp=whatsapp_result,
            email_attempted=True,
            email_sent=False,
            email_status="failed",
            email_error="Falha inesperada no envio do email.",
        )


REVIEW_TEMPLATE_SALONS = {
    "lagos": "LAGOS",
    "praia-da-luz": "LUZ",
}


def send_booking_review_request_whatsapp(booking):
    from .consent_service import consent_authorized
    if not consent_authorized(booking.customer,"review"):
        return WhatsAppResult.ignored("Pedido de avaliação não autorizado.")
    if not whatsapp_enabled():
        return WhatsAppResult.disabled()

    try:
        language = _booking_language(booking)
        salon_code = REVIEW_TEMPLATE_SALONS.get(booking.salon.slug)
        if salon_code is None:
            _logger().warning(
                "Pedido de avaliação WhatsApp ignorado: salão não suportado."
            )
            return WhatsAppResult.ignored("Salão não suportado.")

        variable = (
            f"WHATSAPP_REVIEW_REQUEST_{salon_code}_TEMPLATE_"
            f"{language.upper()}"
        )
        template_name = os.environ.get(variable, "").strip()
        if not template_name:
            _logger().warning(
                "Pedido de avaliação WhatsApp ignorado: template %s não "
                "configurado.",
                variable,
            )
            return WhatsAppResult.ignored(
                f"Template não configurado: {variable}"
            )

        return send_template_message(
            recipient=booking.client_phone,
            template_name=template_name,
            language_code="pt_PT" if language == "pt" else "en_US",
            body_parameters=[booking.client_name],
        )
    except Exception:
        _logger().exception(
            "Falha inesperada no pedido de avaliação WhatsApp da marcação %s",
            getattr(booking, "id", None),
        )
        return WhatsAppResult.failure(
            "Falha inesperada no pedido de avaliação WhatsApp."
        )


def send_whatsapp_reminders(now=None):
    from sqlalchemy.orm import joinedload

    from .app import db
    from .models.models import Booking

    current_time = now or datetime.now(LISBON_TZ)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=LISBON_TZ)
    tomorrow = current_time.astimezone(LISBON_TZ).date() + timedelta(days=1)

    bookings = (
        Booking.query
        .options(
            joinedload(Booking.customer),
            joinedload(Booking.salon),
            joinedload(Booking.service),
        )
        .filter(Booking.appointment_date == tomorrow)
        .order_by(Booking.appointment_time, Booking.id)
        .all()
    )
    sent = ignored = failed = 0

    for booking in bookings:
        from .consent_service import consent_authorized
        if (
            (booking.status or "").lower() == "cancelled"
            or booking.whatsapp_reminder_sent_at is not None
            or not consent_authorized(booking.customer,"whatsapp")
        ):
            ignored += 1
            continue

        result = send_booking_reminder_whatsapp(booking)
        if result.sent:
            try:
                booking.whatsapp_reminder_sent_at = datetime.now(timezone.utc)
                db.session.commit()
                sent += 1
            except Exception:
                db.session.rollback()
                current_app.logger.exception(
                    "Lembrete WhatsApp enviado, mas não foi possível guardar "
                    "o estado da marcação %s",
                    booking.id,
                )
                failed += 1
        elif result.skipped:
            ignored += 1
        else:
            failed += 1

    return WhatsAppReminderStats(
        found=len(bookings),
        sent=sent,
        ignored=ignored,
        failed=failed,
    )


def send_whatsapp_review_requests(now=None):
    from sqlalchemy.orm import joinedload

    from .app import db
    from .consent_service import consent_authorized
    from .graph import send_booking_review_request_email
    from .models.models import Booking
    from .review_service import can_send_review_request, record_review_request_sent

    current_time = now or datetime.now(LISBON_TZ)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=LISBON_TZ)
    current_time = current_time.astimezone(LISBON_TZ)

    bookings = (
        Booking.query
        .options(
            joinedload(Booking.customer),
            joinedload(Booking.salon),
            joinedload(Booking.service),
        )
        .filter(Booking.appointment_date <= current_time.date())
        .order_by(Booking.appointment_date, Booking.appointment_time, Booking.id)
        .all()
    )
    eligible = []
    for booking in bookings:
        appointment_start = datetime.combine(
            booking.appointment_date,
            booking.appointment_time,
            tzinfo=LISBON_TZ,
        )
        review_eligible_at = (
            appointment_start
            + timedelta(minutes=booking.service_duration_minutes + 30)
        )
        if current_time >= review_eligible_at:
            eligible.append(booking)

    sent = ignored = failed = 0
    for booking in eligible:
        allowed, reason, state = can_send_review_request(booking)
        if not allowed:
            if reason == "limit_reached":
                db.session.commit()
            ignored += 1
            continue

        whatsapp_allowed = consent_authorized(booking.customer, "whatsapp") and consent_authorized(booking.customer, "review")
        email_allowed = bool(booking.client_email) and consent_authorized(booking.customer, "email") and consent_authorized(booking.customer, "review")
        if not whatsapp_allowed and not email_allowed:
            ignored += 1
            continue
        language = _booking_language(booking)
        notification = send_whatsapp_with_email_fallback(
            (lambda: send_booking_review_request_whatsapp(booking)) if whatsapp_allowed else None,
            (lambda: send_booking_review_request_email(
                recipient=booking.client_email, language=language,
                client_name=booking.client_name, salon_name=booking.salon.name,
            )) if email_allowed else None,
            context=f"pedido de avaliação da marcação {booking.id}",
        )
        if notification.whatsapp.sent or notification.email_sent:
            try:
                record_review_request_sent(booking, state)
                db.session.commit()
                sent += 1
            except Exception:
                db.session.rollback()
                current_app.logger.exception(
                    "Pedido de avaliação WhatsApp enviado, mas não foi "
                    "possível guardar o estado da marcação %s",
                    booking.id,
                )
                failed += 1
        elif notification.whatsapp.skipped and not notification.email_attempted:
            ignored += 1
        else:
            failed += 1

    return WhatsAppReminderStats(
        found=len(eligible),
        sent=sent,
        ignored=ignored,
        failed=failed,
    )


@click.command("whatsapp-test")
@with_appcontext
def whatsapp_test_command():
    """Envia manualmente o template de teste da Meta."""
    result = send_whatsapp_test_message()
    if result.status == "disabled":
        click.echo(
            "WhatsApp desativado: WHATSAPP_ENABLED não está ativo. "
            "Nenhum pedido foi enviado."
        )
        return
    if result.sent:
        message = "Mensagem WhatsApp aceite pela Meta."
        if result.message_id:
            message += f" Message ID: {result.message_id}"
        click.echo(message)
        return

    raise click.ClickException(result.error or "Falha no envio WhatsApp.")


@click.command("whatsapp-send-reminders")
@with_appcontext
def whatsapp_send_reminders_command():
    """Envia os lembretes WhatsApp das marcações do dia seguinte."""
    stats = send_whatsapp_reminders()
    click.echo(f"Encontradas: {stats.found}")
    click.echo(f"Enviadas: {stats.sent}")
    click.echo(f"Ignoradas: {stats.ignored}")
    click.echo(f"Falhadas: {stats.failed}")


@click.command("whatsapp-send-review-requests")
@with_appcontext
def whatsapp_send_review_requests_command():
    """Envia pedidos de avaliação WhatsApp após as marcações."""
    stats = send_whatsapp_review_requests()
    click.echo(f"Encontradas: {stats.found}")
    click.echo(f"Enviadas: {stats.sent}")
    click.echo(f"Ignoradas: {stats.ignored}")
    click.echo(f"Falhadas: {stats.failed}")
