import os
from html import escape
from datetime import date, datetime, time, timedelta, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests
from msal import ConfidentialClientApplication

from .email_policy import EmailDeliveryResult, should_ignore_test_email


GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"
LISBON_TZ = ZoneInfo("Europe/Lisbon")
REQUEST_TIMEOUT = 20


class GraphError(RuntimeError):
    """Erro numa operação da Microsoft Graph."""


def _settings():
    names = (
        "MS_TENANT_ID",
        "MS_CLIENT_ID",
        "MS_CLIENT_SECRET",
        "MS_MAILBOX",
        "MS_CALENDAR_ID",
    )

    values = {name: os.environ.get(name, "").strip() for name in names}
    missing = [name for name, value in values.items() if not value]

    if missing:
        raise GraphError(
            "Faltam variáveis Microsoft Graph: " + ", ".join(missing)
        )

    return values


def _access_token():
    settings = _settings()

    app = ConfidentialClientApplication(
        client_id=settings["MS_CLIENT_ID"],
        authority=(
            "https://login.microsoftonline.com/"
            + settings["MS_TENANT_ID"]
        ),
        client_credential=settings["MS_CLIENT_SECRET"],
    )

    result = app.acquire_token_for_client(
        scopes=["https://graph.microsoft.com/.default"]
    )

    token = result.get("access_token")

    if not token:
        description = result.get(
            "error_description",
            result.get("error", "Erro desconhecido"),
        )
        raise GraphError(
            "Não foi possível obter o token da Microsoft Graph: "
            + description
        )

    return token


def _request(method, url, **kwargs):
    headers = kwargs.pop("headers", {})
    headers.update({
        "Authorization": f"Bearer {_access_token()}",
        "Accept": "application/json",
    })

    response = requests.request(
        method,
        url,
        headers=headers,
        timeout=REQUEST_TIMEOUT,
        **kwargs,
    )

    if not response.ok:
        try:
            details = response.json()
        except ValueError:
            details = response.text

        raise GraphError(
            f"Microsoft Graph devolveu HTTP {response.status_code}: "
            f"{details}"
        )

    if response.status_code == 204 or not response.content:
        return None

    return response.json()


def _parse_graph_datetime(value):
    date_time = value.get("dateTime", "")
    timezone_name = value.get("timeZone", "")

    parsed = datetime.fromisoformat(
        date_time.replace("Z", "+00:00")
    )

    if parsed.tzinfo is None:
        if timezone_name in ("UTC", "Coordinated Universal Time"):
            parsed = parsed.replace(tzinfo=timezone.utc)
        elif timezone_name in (
            "GMT Standard Time",
            "Europe/Lisbon",
        ):
            parsed = parsed.replace(tzinfo=LISBON_TZ)
        else:
            parsed = parsed.replace(tzinfo=timezone.utc)

    return parsed.astimezone(LISBON_TZ).replace(tzinfo=None)


def get_calendar_events(appointment_date, exclude_event_id=None):
    """Devolve os períodos ocupados do calendário num determinado dia."""

    if not isinstance(appointment_date, date):
        raise TypeError("appointment_date tem de ser uma data.")

    settings = _settings()
    mailbox = quote(settings["MS_MAILBOX"], safe="")
    calendar_id = quote(settings["MS_CALENDAR_ID"], safe="")

    start_lisbon = datetime.combine(
        appointment_date,
        time.min,
        tzinfo=LISBON_TZ,
    )
    end_lisbon = start_lisbon + timedelta(days=1)

    start_utc = start_lisbon.astimezone(timezone.utc)
    end_utc = end_lisbon.astimezone(timezone.utc)

    url = (
        f"{GRAPH_BASE_URL}/users/{mailbox}"
        f"/calendars/{calendar_id}/calendarView"
    )

    data = _request(
        "GET",
        url,
        params={
            "startDateTime": start_utc.isoformat().replace("+00:00", "Z"),
            "endDateTime": end_utc.isoformat().replace("+00:00", "Z"),
            "$select": "id,subject,start,end,isCancelled,showAs",
            "$top": "100",
        },
        headers={
            "Prefer": 'outlook.timezone="Europe/Lisbon"',
        },
    )

    busy_periods = []

    for event in data.get("value", []):
        if exclude_event_id and event.get("id") == exclude_event_id:
            continue

        if event.get("isCancelled"):
            continue

        if event.get("showAs") == "free":
            continue

        event_start = _parse_graph_datetime(event["start"])
        event_end = _parse_graph_datetime(event["end"])

        busy_periods.append((event_start, event_end))

    return busy_periods


def delete_calendar_event(event_id, calendar_id=None):
    if not event_id:
        return True
    settings = _settings()
    mailbox = quote(settings["MS_MAILBOX"], safe="")
    calendar_id = quote(calendar_id or settings["MS_CALENDAR_ID"], safe="")
    encoded_event = quote(event_id, safe="")
    _request("DELETE", f"{GRAPH_BASE_URL}/users/{mailbox}/calendars/{calendar_id}/events/{encoded_event}")
    return True


def create_block_calendar_event(*, calendar_id, salon_name, title, notes,
                                start_datetime, end_datetime):
    settings = _settings()
    mailbox = quote(settings["MS_MAILBOX"], safe="")
    encoded_calendar = quote(calendar_id, safe="")
    payload = {
        "subject": f"[{salon_name}] {title}",
        "body": {"contentType": "text", "content": notes or title},
        "start": {"dateTime": start_datetime.replace(tzinfo=LISBON_TZ).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": "UTC"},
        "end": {"dateTime": end_datetime.replace(tzinfo=LISBON_TZ).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": "UTC"},
        "showAs": "busy",
        "isReminderOn": False,
    }
    event = _request("POST", f"{GRAPH_BASE_URL}/users/{mailbox}/calendars/{encoded_calendar}/events",
                     json=payload, headers={"Content-Type": "application/json"})
    if not event or not event.get("id"):
        raise GraphError("A Microsoft Graph não devolveu o ID do bloqueio.")
    return event["id"]


def update_block_calendar_event(*, event_id, calendar_id, salon_name, title,
                                notes, start_datetime, end_datetime):
    settings = _settings()
    mailbox = quote(settings["MS_MAILBOX"], safe="")
    encoded_calendar = quote(calendar_id, safe="")
    encoded_event = quote(event_id, safe="")
    payload = {
        "subject": f"[{salon_name}] {title}",
        "body": {"contentType": "text", "content": notes or title},
        "start": {"dateTime": start_datetime.replace(tzinfo=LISBON_TZ).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": "UTC"},
        "end": {"dateTime": end_datetime.replace(tzinfo=LISBON_TZ).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": "UTC"},
        "showAs": "busy",
    }
    _request("PATCH", f"{GRAPH_BASE_URL}/users/{mailbox}/calendars/{encoded_calendar}/events/{encoded_event}",
             json=payload, headers={"Content-Type": "application/json"})
    return True


def _calendar_event_payload(
    *,
    salon_name,
    salon_address,
    service_name,
    client_name,
    client_phone,
    client_email,
    notes,
    start_datetime,
    end_datetime,
):
    start_lisbon = start_datetime.replace(tzinfo=LISBON_TZ)
    end_lisbon = end_datetime.replace(tzinfo=LISBON_TZ)

    start_utc = start_lisbon.astimezone(timezone.utc)
    end_utc = end_lisbon.astimezone(timezone.utc)

    description_lines = [
        f"Salão: {salon_name}",
        f"Serviço: {service_name}",
        f"Cliente: {client_name}",
        f"Telefone: {client_phone}",
        f"Email: {client_email or 'Não indicado'}",
        f"Observações: {notes or 'Sem observações'}",
    ]

    return {
        "subject": f"[{salon_name}] {service_name} — {client_name}",
        "body": {
            "contentType": "text",
            "content": "\n".join(description_lines),
        },
        "start": {
            "dateTime": start_utc.strftime("%Y-%m-%dT%H:%M:%S"),
            "timeZone": "UTC",
        },
        "end": {
            "dateTime": end_utc.strftime("%Y-%m-%dT%H:%M:%S"),
            "timeZone": "UTC",
        },
        "location": {
            "displayName": salon_address or salon_name,
        },
        "showAs": "busy",
        "isReminderOn": True,
        "reminderMinutesBeforeStart": 60,
    }


def create_calendar_event(
    *,
    salon_name,
    salon_address,
    service_name,
    client_name,
    client_phone,
    client_email,
    notes,
    start_datetime,
    end_datetime,
):
    """Cria uma marcação no calendário e devolve o ID do evento."""

    settings = _settings()
    mailbox = quote(settings["MS_MAILBOX"], safe="")
    calendar_id = quote(settings["MS_CALENDAR_ID"], safe="")
    payload = _calendar_event_payload(
        salon_name=salon_name,
        salon_address=salon_address,
        service_name=service_name,
        client_name=client_name,
        client_phone=client_phone,
        client_email=client_email,
        notes=notes,
        start_datetime=start_datetime,
        end_datetime=end_datetime,
    )

    url = (
        f"{GRAPH_BASE_URL}/users/{mailbox}"
        f"/calendars/{calendar_id}/events"
    )

    event = _request(
        "POST",
        url,
        json=payload,
        headers={"Content-Type": "application/json"},
    )

    event_id = event.get("id")

    if not event_id:
        raise GraphError("A Microsoft Graph não devolveu o ID do evento.")

    return event_id


def update_calendar_event(
    *,
    event_id,
    salon_name,
    salon_address,
    service_name,
    client_name,
    client_phone,
    client_email,
    notes,
    start_datetime,
    end_datetime,
):
    """Atualiza uma marcação existente no calendário."""

    if not event_id:
        raise GraphError("A marcação não tem um evento Outlook associado.")

    settings = _settings()
    mailbox = quote(settings["MS_MAILBOX"], safe="")
    calendar_id = quote(settings["MS_CALENDAR_ID"], safe="")
    encoded_event_id = quote(event_id, safe="")
    payload = _calendar_event_payload(
        salon_name=salon_name,
        salon_address=salon_address,
        service_name=service_name,
        client_name=client_name,
        client_phone=client_phone,
        client_email=client_email,
        notes=notes,
        start_datetime=start_datetime,
        end_datetime=end_datetime,
    )

    url = (
        f"{GRAPH_BASE_URL}/users/{mailbox}"
        f"/calendars/{calendar_id}/events/{encoded_event_id}"
    )
    _request(
        "PATCH",
        url,
        json=payload,
        headers={"Content-Type": "application/json"},
    )

    return True


def _send_html_email(recipient, subject, body):
    if should_ignore_test_email(recipient):
        return EmailDeliveryResult.ignored_test_address()
    settings = _settings()
    mailbox = quote(settings["MS_MAILBOX"], safe="")
    payload = {
        "message": {
            "subject": subject,
            "body": {
                "contentType": "HTML",
                "content": body,
            },
            "toRecipients": [
                {"emailAddress": {"address": recipient}}
            ],
        },
        "saveToSentItems": True,
    }
    _request(
        "POST",
        f"{GRAPH_BASE_URL}/users/{mailbox}/sendMail",
        json=payload,
        headers={"Content-Type": "application/json"},
    )
    return True


def send_confirmation_email(
    *,
    recipient,
    language,
    client_name,
    salon_name,
    salon_address,
    salon_phone,
    service_name,
    appointment_date,
    appointment_time,
    duration_minutes,
    price,
    cancellation_url=None,
    communication_preferences_url=None,
):
    """Envia a confirmação da marcação para o cliente."""

    if not recipient:
        return False

    if language == "en":
        subject = "Booking confirmation — Mademoiselle"
        body = f"""
        <p>Hello {client_name},</p>
        <p>Your booking has been confirmed.</p>
        <p>
        <strong>Salon:</strong> {salon_name}<br>
        <strong>Service:</strong> {service_name}<br>
        <strong>Date:</strong> {appointment_date.strftime('%d/%m/%Y')}<br>
        <strong>Time:</strong> {appointment_time.strftime('%H:%M')}<br>
        <strong>Duration:</strong> {duration_minutes} minutes<br>
        <strong>Price:</strong> €{price:.2f}<br>
        <strong>Address:</strong> {salon_address}<br>
        <strong>Telephone:</strong> {salon_phone}
        </p>
        <p>Thank you,<br>Mademoiselle Estética &amp; Beleza</p>
        """
    else:
        subject = "Confirmação da sua marcação — Mademoiselle"
        body = f"""
        <p>Olá {client_name},</p>
        <p>A sua marcação foi confirmada.</p>
        <p>
        <strong>Salão:</strong> {salon_name}<br>
        <strong>Serviço:</strong> {service_name}<br>
        <strong>Data:</strong> {appointment_date.strftime('%d/%m/%Y')}<br>
        <strong>Hora:</strong> {appointment_time.strftime('%H:%M')}<br>
        <strong>Duração:</strong> {duration_minutes} minutos<br>
        <strong>Preço:</strong> {price:.2f} €<br>
        <strong>Morada:</strong> {salon_address}<br>
        <strong>Telefone:</strong> {salon_phone}
        </p>
        <p>Obrigada,<br>Mademoiselle Estética &amp; Beleza</p>
        """

    if cancellation_url:
        label = "Cancel appointment" if language == "en" else "Cancelar marcação"
        body += f'<p><a href="{cancellation_url}">{label}</a></p>'
    if communication_preferences_url:
        if language == "en":
            prompt, label = "Would you like to receive news and promotions?", "Choose preferences"
        else:
            prompt, label = "Pretende receber novidades e promoções?", "Escolher preferências"
        body += f'<p>{prompt} <a href="{communication_preferences_url}">{label}</a></p>'
    return _send_html_email(recipient, subject, body)


def send_admin_new_booking_email(*, recipient, booking, detail_url=None):
    """Send the internal new-booking fallback to the explicitly configured address."""
    if not recipient:
        return False
    staff_name = booking.staff_member.name if booking.staff_member else "Sem preferência"
    rows = (
        ("Cliente", booking.client_name), ("Serviço", booking.service.name_pt),
        ("Salão", booking.salon.name),
        ("Data", booking.appointment_date.strftime("%d/%m/%Y")),
        ("Hora", booking.appointment_time.strftime("%H:%M")),
        ("Funcionária", staff_name), ("Telefone", booking.client_phone),
    )
    body = "<h1>Nova marcação</h1>" + "".join(
        f"<p><strong>{label}:</strong> {escape(str(value))}</p>" for label, value in rows
    )
    if booking.client_email:
        body += f"<p><strong>Email:</strong> {escape(booking.client_email)}</p>"
    if detail_url:
        body += f'<p><a href="{escape(detail_url, quote=True)}">Ver marcação</a></p>'
    return _send_html_email(recipient, "Nova marcação — Mademoiselle", body)


def send_booking_updated_email(
    *,
    recipient,
    language,
    client_name,
    salon_name,
    salon_address,
    salon_phone,
    service_name,
    appointment_date,
    appointment_time,
    duration_minutes,
    price,
):
    """Informa o cliente de que a marcação foi alterada."""

    if not recipient:
        return False

    if language == "en":
        subject = "Booking updated — Mademoiselle"
        body = f"""
        <p>Hello {client_name},</p>
        <p>Your booking has been updated.</p>
        <p>
        <strong>Salon:</strong> {salon_name}<br>
        <strong>Service:</strong> {service_name}<br>
        <strong>New date:</strong> {appointment_date.strftime('%d/%m/%Y')}<br>
        <strong>New time:</strong> {appointment_time.strftime('%H:%M')}<br>
        <strong>Duration:</strong> {duration_minutes} minutes<br>
        <strong>Price:</strong> €{price:.2f}<br>
        <strong>Address:</strong> {salon_address}<br>
        <strong>Telephone:</strong> {salon_phone}
        </p>
        <p>Thank you,<br>Mademoiselle Estética &amp; Beleza</p>
        """
    else:
        subject = "Alteração da sua marcação — Mademoiselle"
        body = f"""
        <p>Olá {client_name},</p>
        <p>A sua marcação foi alterada com sucesso.</p>
        <p>
        <strong>Salão:</strong> {salon_name}<br>
        <strong>Serviço:</strong> {service_name}<br>
        <strong>Nova data:</strong> {appointment_date.strftime('%d/%m/%Y')}<br>
        <strong>Nova hora:</strong> {appointment_time.strftime('%H:%M')}<br>
        <strong>Duração:</strong> {duration_minutes} minutos<br>
        <strong>Preço:</strong> {price:.2f} €<br>
        <strong>Morada:</strong> {salon_address}<br>
        <strong>Telefone:</strong> {salon_phone}
        </p>
        <p>Obrigada,<br>Mademoiselle Estética &amp; Beleza</p>
        """

    return _send_html_email(recipient, subject, body)


def send_waiting_list_offer_email(*, recipient, language, client_name, salon_name,
                                  service_name, starts_at, expires_at, accept_url):
    if language == "en":
        subject = "A slot is available"
        body = (
            f"<p>Hello {client_name},</p><p>A slot is available for {service_name} "
            f"at {salon_name} on {starts_at:%d/%m/%Y} at {starts_at:%H:%M}.</p>"
            f"<p><a href=\"{accept_url}\">Accept this slot</a></p>"
            f"<p>This offer expires at {expires_at:%H:%M}.</p>"
        )
    else:
        subject = "Existe uma vaga disponível"
        body = (
            f"<p>Olá {client_name},</p><p>Existe uma vaga disponível para {service_name} "
            f"em {salon_name}, no dia {starts_at:%d/%m/%Y} às {starts_at:%H:%M}.</p>"
            f"<p><a href=\"{accept_url}\">Aceitar esta vaga</a></p>"
            f"<p>A oferta expira às {expires_at:%H:%M}.</p>"
        )
    return _send_html_email(recipient, subject, body)


def send_waiting_list_expired_email(*, recipient, language, client_name):
    if language == "en":
        subject = "Your Waiting List entry has ended"
        message = "We could not find an available appointment matching the dates and times you selected. Your Waiting List entry has ended."
    else:
        subject = "A sua entrada na Lista de Espera terminou"
        message = "Não foi possível encontrar uma vaga compatível com as datas e horários que indicou. A sua entrada na Lista de Espera terminou."
    return _send_html_email(recipient, subject, f"<p>{client_name},</p><p>{message}</p>")


def send_booking_cancellation_email(*, recipient, language, client_name, salon_name,
                                    service_name, appointment):
    if language == "en":
        subject = "Your appointment has been cancelled"
        body = f"<p>Hello {client_name},</p><p>Your {service_name} appointment at {salon_name} on {appointment:%d/%m/%Y} at {appointment:%H:%M} has been cancelled.</p>"
    else:
        subject = "A sua marcação foi cancelada"
        body = f"<p>Olá {client_name},</p><p>A sua marcação de {service_name} em {salon_name}, no dia {appointment:%d/%m/%Y} às {appointment:%H:%M}, foi cancelada.</p>"
    return _send_html_email(recipient, subject, body)


def send_booking_review_request_email(*, recipient, language, client_name, salon_name):
    if language == "en":
        subject = f"How was your visit to {salon_name}?"
        body = f"<p>Hello {client_name},</p><p>We would appreciate your feedback about your visit to {salon_name}.</p>"
    else:
        subject = f"Como foi a sua visita a {salon_name}?"
        body = f"<p>Olá {client_name},</p><p>Gostaríamos de receber a sua avaliação sobre a visita a {salon_name}.</p>"
    return _send_html_email(recipient, subject, body)
