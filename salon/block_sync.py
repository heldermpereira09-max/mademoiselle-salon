from datetime import datetime
import os

from flask import current_app

from .app import db
from .graph import (
    GraphError, create_block_calendar_event, delete_calendar_event,
    update_block_calendar_event,
)
from .time_utils import utc_now


def _title(block):
    return block.reason or ("Bloqueio do dia inteiro" if block.block_type == "salon_full_day" else "Bloqueio parcial")


def calendar_configuration(salon):
    if salon.outlook_calendar_id:
        return salon.outlook_calendar_id, "salon"
    if current_app.config.get("SALON_BLOCKS_USE_GLOBAL_CALENDAR"):
        global_id = os.environ.get("MS_CALENDAR_ID", "").strip()
        if global_id:
            return global_id, "global_compatibility"
    return None, "not_configured"


def sync_block(block):
    block.last_sync_attempt_at = utc_now()
    calendar_id, _ = calendar_configuration(block.salon)
    if not calendar_id:
        block.sync_status = "not_configured"
        block.last_sync_error = "Outlook não configurado para este salão."
        block.outlook_calendar_id = None
        db.session.commit()
        return False
    try:
        kwargs = dict(calendar_id=calendar_id, salon_name=block.salon.name,
                      title=_title(block), notes=block.notes,
                      start_datetime=block.starts_at, end_datetime=block.ends_at)
        if block.outlook_event_id and block.outlook_calendar_id == calendar_id:
            update_block_calendar_event(event_id=block.outlook_event_id, **kwargs)
        else:
            if block.outlook_event_id and block.outlook_calendar_id:
                delete_calendar_event(block.outlook_event_id, block.outlook_calendar_id)
            block.outlook_event_id = create_block_calendar_event(**kwargs)
        block.outlook_calendar_id = calendar_id
        block.sync_status = "synced"
        block.synced_at = utc_now()
        block.last_sync_error = None
        db.session.commit()
        return True
    except GraphError as error:
        db.session.rollback()
        block = db.session.merge(block)
        block.last_sync_attempt_at = utc_now()
        block.sync_status = "failed"
        block.last_sync_error = str(error)[:255]
        db.session.commit()
        current_app.logger.warning("Falha ao sincronizar bloqueio id=%s: %s", block.id, error)
        return False


def remove_block_from_outlook(block):
    block.last_sync_attempt_at = utc_now()
    if not block.outlook_event_id or not block.outlook_calendar_id:
        block.sync_status = "not_configured" if not block.salon.outlook_calendar_id else "removed"
        db.session.commit()
        return True
    try:
        delete_calendar_event(block.outlook_event_id, block.outlook_calendar_id)
        block.outlook_event_id = None
        block.sync_status = "removed"
        block.synced_at = utc_now()
        block.last_sync_error = None
        db.session.commit()
        return True
    except GraphError as error:
        db.session.rollback()
        block = db.session.merge(block)
        block.sync_status = "delete_failed"
        block.last_sync_attempt_at = utc_now()
        block.last_sync_error = str(error)[:255]
        db.session.commit()
        return False
