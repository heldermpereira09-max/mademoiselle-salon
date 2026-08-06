from datetime import date, time
from unittest.mock import Mock, patch

import pytest
import requests

from salon.whatsapp_service import (
    WhatsAppResult,
    normalize_whatsapp_number,
    send_booking_confirmation_whatsapp,
    send_booking_update_whatsapp,
    send_template_message,
)
from salon.models.models import Booking, Customer, Salon, Service, ServiceCategory


WHATSAPP_ENV_NAMES = (
    "WHATSAPP_ENABLED",
    "WHATSAPP_ACCESS_TOKEN",
    "WHATSAPP_PHONE_NUMBER_ID",
    "WHATSAPP_API_VERSION",
    "WHATSAPP_TEST_RECIPIENT",
    "WHATSAPP_TEST_TEMPLATE_NAME",
    "WHATSAPP_TEST_TEMPLATE_LANGUAGE",
    "WHATSAPP_BOOKING_CONFIRMATION_TEMPLATE_PT",
    "WHATSAPP_BOOKING_CONFIRMATION_TEMPLATE_EN",
    "WHATSAPP_BOOKING_UPDATE_TEMPLATE_PT",
    "WHATSAPP_BOOKING_UPDATE_TEMPLATE_EN",
)


@pytest.fixture
def whatsapp_env(monkeypatch):
    for name in WHATSAPP_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("WHATSAPP_ENABLED", "true")
    monkeypatch.setenv("WHATSAPP_ACCESS_TOKEN", "unit-test-placeholder")
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "unit-test-phone-id")
    monkeypatch.setenv("WHATSAPP_API_VERSION", "v25.0")


def _booking(language):
    salon = Salon(name="Lagos", slug="lagos")
    category = ServiceCategory(
        salon=salon, name_pt="Manicure", name_en="Manicure"
    )
    service = Service(
        category=category,
        name_pt="Manicure Completa",
        name_en="Complete Manicure",
        duration_minutes=30,
        price=25,
    )
    customer = Customer(
        name="Ana",
        phone="912 345 678",
        phone_normalized="+351912345678",
        preferred_language=language,
    )
    return Booking(
        customer=customer,
        salon=salon,
        service=service,
        service_duration_minutes=service.duration_minutes,
        client_name="Ana",
        client_phone="912 345 678",
        appointment_date=date(2026, 8, 4),
        appointment_time=time(10, 30),
    )


@pytest.mark.parametrize(
    ("language", "env_name", "template_name", "language_code", "service_name"),
    [
        (
            "pt",
            "WHATSAPP_BOOKING_CONFIRMATION_TEMPLATE_PT",
            "confirmar_pt",
            "pt_PT",
            "Manicure Completa",
        ),
        (
            "en",
            "WHATSAPP_BOOKING_CONFIRMATION_TEMPLATE_EN",
            "confirm_en",
            "en_US",
            "Complete Manicure",
        ),
    ],
)
def test_booking_confirmation_selects_language_and_parameter_order(
    whatsapp_env,
    monkeypatch,
    language,
    env_name,
    template_name,
    language_code,
    service_name,
):
    monkeypatch.setenv(env_name, template_name)

    with patch("salon.whatsapp_service.send_template_message") as send_mock:
        send_booking_confirmation_whatsapp(_booking(language))

    send_mock.assert_called_once_with(
        recipient="912 345 678",
        template_name=template_name,
        language_code=language_code,
        body_parameters=[
            "Ana",
            "Lagos",
            service_name,
            "04/08/2026",
            "10:30",
        ],
    )


def test_booking_update_preserves_existing_template_parameter_order(
    whatsapp_env, monkeypatch
):
    monkeypatch.setenv("WHATSAPP_BOOKING_UPDATE_TEMPLATE_PT", "update_pt")

    with patch("salon.whatsapp_service.send_template_message") as send_mock:
        send_booking_update_whatsapp(_booking("pt"))

    assert send_mock.call_args.kwargs["body_parameters"] == [
        "Ana",
        "Manicure Completa",
        "04/08/2026",
        "10:30",
        "Lagos",
    ]


def test_unexpected_booking_send_failure_is_contained_and_logged(
    app, whatsapp_env, monkeypatch
):
    monkeypatch.setenv(
        "WHATSAPP_BOOKING_CONFIRMATION_TEMPLATE_PT", "confirmar_pt"
    )
    with (
        app.app_context(),
        patch(
            "salon.whatsapp_service.send_template_message",
            side_effect=RuntimeError("unexpected failure"),
        ),
        patch.object(app.logger, "exception") as logger_mock,
    ):
        result = send_booking_confirmation_whatsapp(_booking("pt"))

    assert result.status == "failed"
    logger_mock.assert_called_once()


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("916616433", "351916616433"),
        ("+351 916 616 433", "351916616433"),
        ("00351 916616433", "351916616433"),
        ("351916616433", "351916616433"),
    ],
)
def test_normalize_whatsapp_number(value, expected):
    assert normalize_whatsapp_number(value) == expected


@pytest.mark.parametrize("value", [None, "", "abc", "123"])
def test_normalize_whatsapp_number_rejects_invalid_values(value):
    assert normalize_whatsapp_number(value) is None


def test_disabled_integration_does_not_call_api(monkeypatch):
    monkeypatch.setenv("WHATSAPP_ENABLED", "false")

    with patch("salon.whatsapp_service.requests.post") as post_mock:
        result = send_template_message(
            "916616433", "hello_world", "en_US"
        )

    assert result == WhatsAppResult.disabled()
    post_mock.assert_not_called()


def test_incomplete_configuration_does_not_call_api(monkeypatch):
    monkeypatch.setenv("WHATSAPP_ENABLED", "true")
    monkeypatch.delenv("WHATSAPP_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("WHATSAPP_PHONE_NUMBER_ID", raising=False)

    with patch("salon.whatsapp_service.requests.post") as post_mock:
        result = send_template_message(
            "916616433", "hello_world", "en_US"
        )

    assert result.status == "failed"
    assert "incompleta" in result.error
    post_mock.assert_not_called()


def test_template_request_without_parameters(whatsapp_env):
    response = Mock(ok=True, status_code=200)
    response.json.return_value = {"messages": [{"id": "wamid.test"}]}

    with patch(
        "salon.whatsapp_service.requests.post", return_value=response
    ) as post_mock:
        result = send_template_message(
            "+351 916 616 433", "hello_world", "en_US"
        )

    assert result.sent is True
    assert result.http_status == 200
    assert result.message_id == "wamid.test"
    request = post_mock.call_args
    assert request.args[0] == (
        "https://graph.facebook.com/v25.0/unit-test-phone-id/messages"
    )
    assert request.kwargs["timeout"] == 20
    assert request.kwargs["headers"] == {
        "Authorization": "Bearer unit-test-placeholder",
        "Content-Type": "application/json",
    }
    assert request.kwargs["json"] == {
        "messaging_product": "whatsapp",
        "to": "351916616433",
        "type": "template",
        "template": {
            "name": "hello_world",
            "language": {"code": "en_US"},
        },
    }


def test_template_request_with_body_parameters(whatsapp_env):
    response = Mock(ok=True, status_code=201)
    response.json.return_value = {"messages": [{"id": "wamid.created"}]}

    with patch(
        "salon.whatsapp_service.requests.post", return_value=response
    ) as post_mock:
        result = send_template_message(
            "916616433",
            "booking_confirmation",
            "pt_PT",
            body_parameters=["Ana", "Manicure"],
        )

    assert result.sent is True
    assert result.http_status == 201
    assert post_mock.call_args.kwargs["json"]["template"][
        "components"
    ] == [
        {
            "type": "body",
            "parameters": [
                {"type": "text", "text": "Ana"},
                {"type": "text", "text": "Manicure"},
            ],
        }
    ]


def test_http_400_is_handled_without_exposing_token(
    whatsapp_env,
    caplog,
):
    response = Mock(ok=False, status_code=400)

    with patch(
        "salon.whatsapp_service.requests.post", return_value=response
    ):
        result = send_template_message(
            "916616433", "hello_world", "en_US"
        )

    assert result.status == "failed"
    assert result.http_status == 400
    assert "unit-test-placeholder" not in caplog.text
    assert "351916616433" not in caplog.text


@pytest.mark.parametrize(
    ("exception", "expected"),
    [
        (requests.Timeout(), "Timeout"),
        (requests.ConnectionError(), "ligação"),
    ],
)
def test_network_errors_are_handled(whatsapp_env, exception, expected):
    with patch(
        "salon.whatsapp_service.requests.post",
        side_effect=exception,
    ):
        result = send_template_message(
            "916616433", "hello_world", "en_US"
        )

    assert result.status == "failed"
    assert expected in result.error


def test_whatsapp_cli_when_disabled(app, monkeypatch):
    monkeypatch.setenv("WHATSAPP_ENABLED", "false")
    runner = app.test_cli_runner()

    with patch("salon.whatsapp_service.requests.post") as post_mock:
        result = runner.invoke(args=["whatsapp-test"])

    assert result.exit_code == 0
    assert "WhatsApp desativado" in result.output
    post_mock.assert_not_called()


def test_whatsapp_cli_success(app):
    runner = app.test_cli_runner()
    success = WhatsAppResult.success(200, "wamid.cli-test")

    with patch(
        "salon.whatsapp_service.send_whatsapp_test_message",
        return_value=success,
    ):
        result = runner.invoke(args=["whatsapp-test"])

    assert result.exit_code == 0
    assert "aceite pela Meta" in result.output
    assert "wamid.cli-test" in result.output
