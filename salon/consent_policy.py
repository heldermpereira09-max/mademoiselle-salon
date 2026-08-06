"""Single source of truth for booking consent wording and versioning."""

from .consent_service import current_consents, record_consent


BOOKING_CONSENT_TEXT_VERSION = "booking-contacts-2026-08-v1"
BOOKING_OPERATIONAL_NOTICE = "Estes contactos serão utilizados apenas para informações relacionadas com a sua marcação."
BOOKING_CONSENTS = {
    "whatsapp": {
        "group": "operational", "label": "WhatsApp operacional",
        "text": "Confirmação, alteração, cancelamento e lembrete da marcação por WhatsApp.",
    },
    "email": {
        "group": "operational", "label": "Email operacional",
        "text": "Confirmação, alteração, cancelamento e lembrete da marcação por email.",
    },
    "marketing_whatsapp": {
        "group": "marketing", "label": "Marketing por WhatsApp",
        "text": "Aceito receber novidades e promoções por WhatsApp.",
    },
    "marketing_email": {
        "group": "marketing", "label": "Marketing por email",
        "text": "Aceito receber novidades e promoções por email.",
    },
    "review": {
        "group": "review", "label": "Pedido de avaliação",
        "text": "Aceito receber um pedido de avaliação após a marcação.",
    },
}
CHOICES = ("unchanged", "granted", "denied")


def consent_choices(form, *, default="unchanged"):
    return {key: form.get(f"consent_{key}", default) for key in BOOKING_CONSENTS}


def effective_consents(customer, choices):
    existing = current_consents(customer) if customer else {}
    result = {}
    for key in BOOKING_CONSENTS:
        choice = choices.get(key, "unchanged")
        if choice == "granted": result[key] = True
        elif choice == "denied": result[key] = False
        else: result[key] = bool(existing.get(key) and existing[key].granted)
    return result


def validate_booking_consents(customer, choices, *, phone, email, required=True,
                              allow_unchanged=None):
    if any(value not in CHOICES for value in choices.values()):
        return ["Escolha um estado válido para cada consentimento."], {}
    if allow_unchanged is None:
        allow_unchanged = customer is not None
    if not allow_unchanged and any(value == "unchanged" for value in choices.values()):
        return ["“Não alterar” só está disponível para uma cliente existente identificada."], {}
    effective = effective_consents(customer, choices)
    errors = []
    if required and not (effective["whatsapp"] or effective["email"]):
        errors.append("Selecione pelo menos um canal para comunicações operacionais da marcação.")
    if effective["whatsapp"] and not phone:
        errors.append("O WhatsApp operacional exige um telefone válido.")
    email_valid = bool(email and "@" in email and "." in email.rsplit("@", 1)[-1])
    if effective["email"] and not email_valid:
        errors.append("O email operacional exige um endereço de email válido.")
    if effective["marketing_whatsapp"] and not phone:
        errors.append("O marketing por WhatsApp exige um telefone válido.")
    if effective["marketing_email"] and not email_valid:
        errors.append("O marketing por email exige um endereço de email válido.")
    return errors, effective


def apply_booking_consents(customer, choices, *, source, administrator=None):
    existing = current_consents(customer)
    changed = []
    for key, choice in choices.items():
        if choice == "unchanged": continue
        granted = choice == "granted"
        current = existing.get(key)
        if current is not None and bool(current.granted) == granted: continue
        record_consent(customer, key, granted, source, BOOKING_CONSENT_TEXT_VERSION, administrator)
        changed.append(key)
    customer.marketing_consent = any(
        bool((current_consents(customer).get(key) and current_consents(customer)[key].granted))
        for key in ("marketing_whatsapp", "marketing_email")
    )
    return changed
