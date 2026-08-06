import os
from datetime import datetime, timezone

from .app import db
from .models.models import CustomerSalonReviewState


DEFAULT_REVIEW_REQUEST_MAX_PER_CUSTOMER_SALON = 3


def review_request_limit():
    try:
        value = int(os.environ.get(
            "REVIEW_REQUEST_MAX_PER_CUSTOMER_SALON",
            DEFAULT_REVIEW_REQUEST_MAX_PER_CUSTOMER_SALON,
        ))
    except (TypeError, ValueError):
        return DEFAULT_REVIEW_REQUEST_MAX_PER_CUSTOMER_SALON
    return max(1, value)


def review_state(customer_id, salon_id, *, create=False):
    state = CustomerSalonReviewState.query.filter_by(
        customer_id=customer_id, salon_id=salon_id
    ).first()
    if state is None and create:
        state = CustomerSalonReviewState(customer_id=customer_id, salon_id=salon_id)
        db.session.add(state)
        db.session.flush()
    return state


def can_send_review_request(booking):
    if (booking.status or "").lower() != "completed":
        return False, "booking_not_completed", None
    if not booking.customer_id:
        return False, "customer_missing", None
    if not booking.salon_id:
        return False, "salon_missing", None
    if booking.whatsapp_review_request_sent_at is not None:
        return False, "booking_already_requested", None
    state = review_state(booking.customer_id, booking.salon_id, create=True)
    if state.reviewed_at is not None:
        return False, "salon_already_reviewed", state
    limit = review_request_limit()
    if state.requests_sent >= limit:
        if state.limit_reached_at is None:
            state.limit_reached_at = datetime.now(timezone.utc)
        return False, "limit_reached", state
    return True, None, state


def record_review_request_sent(booking, state, *, sent_at=None):
    sent_at = sent_at or datetime.now(timezone.utc)
    booking.whatsapp_review_request_sent_at = sent_at
    state.requests_sent += 1
    state.last_request_at = sent_at
    if state.requests_sent >= review_request_limit():
        state.limit_reached_at = sent_at


def mark_customer_salon_reviewed(customer_id, salon_id, *, reviewed_at=None):
    state = review_state(customer_id, salon_id, create=True)
    if state.reviewed_at is None:
        state.reviewed_at = reviewed_at or datetime.now(timezone.utc)
    return state


def reset_review_request_counter(state):
    state.requests_sent = 0
    state.last_request_at = None
    state.limit_reached_at = None
    state.reset_count += 1
    return state
