from unittest.mock import patch

import pytest

from salon.email_policy import (
    EmailDeliveryResult,
    TEST_EMAIL_IGNORED_STATUS,
    is_test_email_address,
)
from salon.graph import _send_html_email
from salon.whatsapp_service import WhatsAppResult, send_whatsapp_with_email_fallback


@pytest.mark.parametrize(
    "address",
    (
        "client@example.com",
        "CLIENT@EXAMPLE.ORG",
        "client@subdomain.example.net",
    ),
)
def test_reserved_test_domains_are_detected(address):
    assert is_test_email_address(address)


def test_reserved_address_is_ignored_before_graph_configuration(app):
    with app.app_context(), patch.dict(app.config, {"TESTING": False}), patch(
        "salon.graph._settings"
    ) as settings, patch("salon.graph._request") as graph_request:
        result = _send_html_email("client@example.com", "Subject", "<p>Body</p>")

    assert isinstance(result, EmailDeliveryResult)
    assert result.status == TEST_EMAIL_IGNORED_STATUS
    assert result.skipped is True
    assert result.sent is False
    assert bool(result) is False
    settings.assert_not_called()
    graph_request.assert_not_called()


def test_testing_keeps_reserved_addresses_available_to_graph_mock(app):
    settings = {
        "MS_MAILBOX": "salon@example.invalid",
    }
    with app.app_context(), patch("salon.graph._settings", return_value=settings), patch(
        "salon.graph._request"
    ) as graph_request:
        result = _send_html_email("client@example.com", "Subject", "<p>Body</p>")

    assert result is True
    graph_request.assert_called_once()


def test_ignored_email_is_not_reported_as_successful_fallback(app):
    ignored = EmailDeliveryResult.ignored_test_address()
    with app.app_context():
        result = send_whatsapp_with_email_fallback(
            lambda: WhatsAppResult.failure("WhatsApp unavailable"),
            lambda: ignored,
        )

    assert result.email_attempted is True
    assert result.email_sent is False
    assert result.email_status == TEST_EMAIL_IGNORED_STATUS
    assert result.email_error == TEST_EMAIL_IGNORED_STATUS
