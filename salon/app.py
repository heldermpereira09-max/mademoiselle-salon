import ast
import os
import struct
from flask import Flask, render_template, request, redirect, url_for, flash, session, jsonify
from flask_babel import Babel, gettext as _
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from datetime import datetime, date, time, timedelta
from dotenv import load_dotenv


def _parse_po_string(value: str) -> str:
    return ast.literal_eval(value)


def _read_po_translations(po_path: str) -> dict[str, str]:
    translations = {}
    msgid = None
    msgstr = None
    state = None

    with open(po_path, "r", encoding="utf-8") as po_file:
        for raw_line in po_file:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue

            if line.startswith("msgid "):
                if msgid is not None and msgstr is not None:
                    translations[msgid] = msgstr
                msgid = _parse_po_string(line[6:])
                msgstr = ""
                state = "msgid"
                continue

            if line.startswith("msgstr "):
                msgstr = _parse_po_string(line[7:])
                state = "msgstr"
                continue

            if line.startswith('"') and state == "msgid":
                msgid += _parse_po_string(line)
            elif line.startswith('"') and state == "msgstr":
                msgstr += _parse_po_string(line)

    if msgid is not None and msgstr is not None:
        translations[msgid] = msgstr

    return translations


def _write_mo_file(mo_path: str, translations: dict[str, str]) -> None:
    keys = sorted(translations.keys())

    ids = b""
    strs = b""
    offsets = []

    for key in keys:
        encoded_key = key.encode("utf-8")
        encoded_str = translations[key].encode("utf-8")
        offsets.append((len(encoded_key), len(ids), len(encoded_str), len(strs)))
        ids += encoded_key + b"\0"
        strs += encoded_str + b"\0"

    n = len(keys)
    orig_table_offset = 7 * 4
    trans_table_offset = orig_table_offset + n * 8
    ids_offset = trans_table_offset + n * 8
    strs_offset = ids_offset + len(ids)

    with open(mo_path, "wb") as mo_file:
        mo_file.write(struct.pack("Iiiiiii", 0x950412de, 0, n, orig_table_offset, trans_table_offset, 0, 0))

        for orig_length, orig_offset, trans_length, trans_offset in offsets:
            mo_file.write(struct.pack("II", orig_length, ids_offset + orig_offset))

        for orig_length, orig_offset, trans_length, trans_offset in offsets:
            mo_file.write(struct.pack("II", trans_length, strs_offset + trans_offset))

        mo_file.write(ids)
        mo_file.write(strs)


def _compile_translations(app: Flask) -> None:
    translations_dir = app.config.get("BABEL_TRANSLATION_DIRECTORIES", "translations")
    if not os.path.isabs(translations_dir):
        translations_dir = os.path.join(app.root_path, translations_dir)

    for lang in app.config.get("BABEL_SUPPORTED_LOCALES", []):
        po_path = os.path.join(translations_dir, lang, "LC_MESSAGES", "messages.po")
        mo_path = os.path.join(translations_dir, lang, "LC_MESSAGES", "messages.mo")

        if not os.path.exists(po_path):
            continue

        os.makedirs(os.path.dirname(mo_path), exist_ok=True)

        try:
            translations = _read_po_translations(po_path)
            _write_mo_file(mo_path, translations)
        except Exception as e:
            print(f"Erro ao compilar traduções {lang}: {e}")


load_dotenv()

db = SQLAlchemy()
migrate = Migrate()

def create_app(test_config=None):
    app = Flask(__name__)

    app.secret_key = os.environ.get(
        "SESSION_SECRET",
        "dev-secret-key"
    )

    db_url = os.environ.get("DATABASE_URL")

    if not db_url:
        db_url = "sqlite:///salon.db"

    if db_url.startswith("postgres://"):
        db_url = db_url.replace(
            "postgres://",
            "postgresql://",
            1
        )

    app.config["SQLALCHEMY_DATABASE_URI"] = db_url
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    app.config["BABEL_DEFAULT_LOCALE"] = "pt"
    app.config["BABEL_SUPPORTED_LOCALES"] = ["pt", "en"]
    app.config["BABEL_TRANSLATION_DIRECTORIES"] = "translations"
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=8)
    enabled_values = {"1", "true", "yes", "on"}
    app.config.setdefault("WAITING_LIST_NOTIFICATIONS_ENABLED",
        os.environ.get("WAITING_LIST_NOTIFICATIONS_ENABLED", "false").lower() in enabled_values)
    app.config.setdefault("WAITING_LIST_WHATSAPP_ENABLED",
        os.environ.get("WAITING_LIST_WHATSAPP_ENABLED", "false").lower() in enabled_values)
    app.config.setdefault("WAITING_LIST_EMAIL_FALLBACK",
        os.environ.get("WAITING_LIST_EMAIL_FALLBACK", "true").lower() in enabled_values)
    try:
        waiting_list_retry_limit = max(1, int(os.environ.get("WAITING_LIST_NOTIFICATION_RETRY_LIMIT", "3")))
    except ValueError:
        waiting_list_retry_limit = 3
    app.config.setdefault("WAITING_LIST_NOTIFICATION_RETRY_LIMIT", waiting_list_retry_limit)
    try:
        waiting_list_offer_ttl = max(1, int(os.environ.get("WAITING_LIST_OFFER_TTL_MINUTES", "30")))
    except ValueError:
        waiting_list_offer_ttl = 30
    app.config.setdefault("WAITING_LIST_OFFER_TTL_MINUTES", waiting_list_offer_ttl)
    app.config.setdefault("WAITING_LIST_PUBLIC_BASE_URL",
        os.environ.get("WAITING_LIST_PUBLIC_BASE_URL", "").rstrip("/"))
    app.config.setdefault("BOOKING_CANCEL_ENABLED",
        os.environ.get("BOOKING_CANCEL_ENABLED", "false").lower() in enabled_values)
    try:
        booking_cancel_ttl = max(1, int(os.environ.get("BOOKING_CANCEL_TOKEN_TTL_HOURS", "168")))
    except ValueError:
        booking_cancel_ttl = 168
    app.config.setdefault("BOOKING_CANCEL_TOKEN_TTL_HOURS", booking_cancel_ttl)
    app.config.setdefault("BOOKING_CANCEL_RATE_LIMIT", os.environ.get("BOOKING_CANCEL_RATE_LIMIT", "10/minute"))
    app.config.setdefault("BOOKING_CANCEL_PUBLIC_BASE_URL", os.environ.get("BOOKING_CANCEL_PUBLIC_BASE_URL", "").rstrip("/"))
    app.config.setdefault("BOOKING_ADMIN_NOTIFICATIONS_ENABLED",
        os.environ.get("BOOKING_ADMIN_NOTIFICATIONS_ENABLED", "false").lower() in enabled_values)
    app.config.setdefault("BOOKING_ADMIN_NOTIFICATION_PHONE",
        os.environ.get("BOOKING_ADMIN_NOTIFICATION_PHONE", "").strip())
    app.config.setdefault("BOOKING_ADMIN_NOTIFICATION_EMAIL",
        os.environ.get("BOOKING_ADMIN_NOTIFICATION_EMAIL", "").strip())
    app.config.setdefault("ADMIN_PUBLIC_BASE_URL",
        os.environ.get("ADMIN_PUBLIC_BASE_URL", "").rstrip("/"))
    app.config.setdefault("WHATSAPP_ADMIN_NEW_BOOKING_TEMPLATE_PT",
        os.environ.get("WHATSAPP_ADMIN_NEW_BOOKING_TEMPLATE_PT", "").strip())
    app.config.setdefault("SALON_BLOCKS_USE_GLOBAL_CALENDAR",
        os.environ.get("SALON_BLOCKS_USE_GLOBAL_CALENDAR", "false").lower() in enabled_values)
    try:
        waiting_list_max_days=max(1,int(os.environ.get("WAITING_LIST_MAX_DAYS","30")))
    except ValueError:
        waiting_list_max_days=30
    app.config.setdefault("WAITING_LIST_MAX_DAYS",waiting_list_max_days)
    for key,default in (("BOOKING_ALTERNATIVE_SEARCH_DAYS",14),("BOOKING_ALTERNATIVE_MAX_RESULTS",4),("BOOKING_ALTERNATIVE_MIN_GAP_MINUTES",120),("WAITING_LIST_NEARBY_DAYS_THRESHOLD",3)):
        try:value=max(1,int(os.environ.get(key,str(default))))
        except ValueError:value=default
        app.config.setdefault(key,value)

    if test_config:
        app.config.update(test_config)

    from .time_utils import format_lisbon_datetime
    from .block_intervals import format_block_interval
    from .waiting_list_service import waiting_status_label
    app.jinja_env.filters["lisbon_datetime"] = format_lisbon_datetime
    app.jinja_env.filters["block_interval_label"] = format_block_interval
    app.jinja_env.filters["waiting_status_label"] = waiting_status_label

    db.init_app(app)
    migrate.init_app(app, db)

    _compile_translations(app)

    babel = Babel()

    def get_locale():
        lang = session.get("lang")

        if lang and lang in ["pt", "en"]:
            return lang

        return request.accept_languages.best_match(
            ["pt", "en"],
            default="pt"
        )

    babel.init_app(
        app,
        locale_selector=get_locale
    )

    from .routes import main
    app.register_blueprint(main)

    from .admin import admin
    app.register_blueprint(admin)

    from .opening_hours_service import formatted_schedule

    @app.context_processor
    def schedule_template_helpers():
        from .public_contact import PUBLIC_CONTACT
        return {
            "formatted_schedule": formatted_schedule,
            "public_contact": PUBLIC_CONTACT,
        }

    @app.context_processor
    def consent_template_helpers():
        from .consent_policy import BOOKING_CONSENTS, BOOKING_CONSENT_TEXT_VERSION, BOOKING_OPERATIONAL_NOTICE
        return {"booking_consent_definitions":BOOKING_CONSENTS,
                "booking_consent_text_version":BOOKING_CONSENT_TEXT_VERSION,
                "booking_operational_notice":BOOKING_OPERATIONAL_NOTICE}

    from .admin.cli import create_admin_command, rebuild_customer_search_command
    app.cli.add_command(create_admin_command)
    app.cli.add_command(rebuild_customer_search_command)

    from .whatsapp_service import (
        whatsapp_send_reminders_command,
        whatsapp_send_review_requests_command,
        whatsapp_test_command,
    )
    app.cli.add_command(whatsapp_test_command)
    app.cli.add_command(whatsapp_send_reminders_command)
    app.cli.add_command(whatsapp_send_review_requests_command)

    from .waiting_list_operations import process_expired_and_advance, scan_waiting_list

    @app.cli.command("waiting-list-scan")
    def waiting_list_scan_command():
        result = scan_waiting_list()
        print(
            f"Entradas: {result['entries']}; vagas analisadas: {result['slots']}; "
            f"oportunidades: {result['opportunities']}; ofertas criadas: {result['offers']}; "
            f"WhatsApps: {result['whatsapp_sent']}; emails: {result['emails_sent']}; "
            f"falhas: {result['failures']}; ignorados: {result['ignored']}."
        )

    @app.cli.command("waiting-list-process-expired")
    def waiting_list_process_expired_command():
        result = process_expired_and_advance()
        print(f"Ofertas expiradas: {result['expired']}; passagens ao cliente seguinte: {result['advanced']}; "
              f"WhatsApps: {result['whatsapp_sent']}; emails: {result['emails_sent']}; "
              f"falhas: {result['failures']}; ignorados: {result['ignored']}.")

    @app.cli.command("seed-data")
    def seed_data_command():
        from .models import seed_data
        seed_data()

    return app
