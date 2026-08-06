from unittest.mock import Mock, patch

import pytest

from salon.whatsapp_service import (
    WhatsAppResult,
    send_whatsapp_with_email_fallback,
)


def test_whatsapp_success_prevents_email(app):
    email_sender = Mock(return_value=True)
    with app.app_context():
        result = send_whatsapp_with_email_fallback(
            lambda: WhatsAppResult.success(200),
            email_sender,
        )

    assert result.whatsapp.sent is True
    assert result.email_attempted is False
    email_sender.assert_not_called()


@pytest.mark.parametrize(
    "whatsapp_result",
    [
        WhatsAppResult.disabled(),
        WhatsAppResult.ignored("template não configurado"),
        WhatsAppResult.failure("Meta indisponível"),
    ],
)
def test_whatsapp_not_sent_uses_email_fallback(app, whatsapp_result):
    email_sender = Mock(return_value=True)
    with app.app_context():
        result = send_whatsapp_with_email_fallback(
            lambda: whatsapp_result,
            email_sender,
        )

    assert result.email_attempted is True
    assert result.email_sent is True
    email_sender.assert_called_once()


def test_unexpected_whatsapp_exception_uses_email_fallback(app):
    email_sender = Mock(return_value=True)
    with app.app_context(), patch.object(
        app.logger, "exception"
    ) as logger_mock:
        result = send_whatsapp_with_email_fallback(
            Mock(side_effect=RuntimeError("unexpected")),
            email_sender,
        )

    assert result.email_sent is True
    email_sender.assert_called_once()
    logger_mock.assert_called_once()


def test_email_failure_is_contained(app):
    with app.app_context(), patch.object(
        app.logger, "exception"
    ) as logger_mock:
        result = send_whatsapp_with_email_fallback(
            lambda: WhatsAppResult.failure("Meta indisponível"),
            Mock(side_effect=RuntimeError("Graph indisponível")),
        )

    assert result.email_attempted is True
    assert result.email_sent is False
    logger_mock.assert_called_once()
