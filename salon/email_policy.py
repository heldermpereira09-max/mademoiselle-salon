from dataclasses import dataclass

from flask import current_app, has_app_context


TEST_EMAIL_DOMAINS = frozenset({"example.com", "example.org", "example.net"})
TEST_EMAIL_IGNORED_STATUS = "ignorado — endereço de teste"


@dataclass(frozen=True)
class EmailDeliveryResult:
    status: str
    sent: bool = False
    skipped: bool = False
    error: str | None = None

    def __bool__(self):
        return self.sent

    @classmethod
    def ignored_test_address(cls):
        return cls(
            status=TEST_EMAIL_IGNORED_STATUS,
            skipped=True,
            error=TEST_EMAIL_IGNORED_STATUS,
        )


def email_domain(value):
    address = str(value or "").strip().lower()
    if "@" not in address:
        return ""
    return address.rsplit("@", 1)[1].rstrip(".")


def is_test_email_address(value):
    domain = email_domain(value)
    return any(
        domain == reserved or domain.endswith(f".{reserved}")
        for reserved in TEST_EMAIL_DOMAINS
    )


def should_ignore_test_email(value):
    testing = bool(current_app.config.get("TESTING")) if has_app_context() else False
    return not testing and is_test_email_address(value)
