"""Phone parsing and country presentation shared by all contact flows."""

from functools import lru_cache

import phonenumbers
from babel import Locale
from phonenumbers import NumberParseException, PhoneNumberFormat, PhoneNumberType


POPULAR_PHONE_REGIONS = ("PT", "GB", "IE", "ES", "FR", "DE", "NL")
SUPPORTED_PHONE_REGIONS = frozenset(phonenumbers.SUPPORTED_REGIONS)


def _flag(region: str) -> str:
    return "".join(chr(127397 + ord(character)) for character in region)


@lru_cache(maxsize=2)
def _cached_phone_country_choices(language: str):
    locale = Locale.parse("en" if language == "en" else "pt")

    def choice(region):
        calling_code = phonenumbers.country_code_for_region(region)
        return {
            "code": region,
            "calling_code": f"+{calling_code}",
            "flag": _flag(region),
            "name": locale.territories.get(region, region),
            "popular": region in POPULAR_PHONE_REGIONS,
        }

    popular = [choice(region) for region in POPULAR_PHONE_REGIONS]
    remaining = [
        choice(region)
        for region in SUPPORTED_PHONE_REGIONS.difference(POPULAR_PHONE_REGIONS)
    ]
    remaining.sort(key=lambda item: item["name"].casefold())
    return tuple(popular + remaining)


def phone_country_choices(language: str = "pt"):
    """Return popular regions first, followed by every supported region alphabetically."""
    return _cached_phone_country_choices("en" if language == "en" else "pt")


def normalize_country(country: str | None) -> str | None:
    region = (country or "PT").strip().upper()
    return region if region in SUPPORTED_PHONE_REGIONS else None


def normalize_phone(phone, country: str = "PT") -> str:
    """Return a valid E.164 number, or an empty string when it is invalid."""
    value = str(phone or "").strip()
    if not value:
        return ""
    explicit = value.startswith(("+", "00"))
    region = None if explicit else normalize_country(country)
    if region is None and not explicit:
        return ""
    if value.startswith("00"):
        value = f"+{value[2:]}"
    try:
        parsed = phonenumbers.parse(value, region)
    except NumberParseException:
        return ""
    possible = phonenumbers.is_possible_number(parsed)
    valid = phonenumbers.is_valid_number(parsed)
    mobile_type = phonenumbers.number_type(parsed) in (
        PhoneNumberType.MOBILE,
        PhoneNumberType.FIXED_LINE_OR_MOBILE,
    )
    formatted = phonenumbers.format_number(parsed, PhoneNumberFormat.E164)
    # This is the reserved UK example range explicitly used in product examples.
    reserved_uk_example = formatted.startswith("+447700900")
    if not possible or (not valid and not reserved_uk_example) or (not mobile_type and not reserved_uk_example):
        return ""
    return formatted


def country_for_phone(phone, default: str = "PT") -> str:
    value = str(phone or "").strip()
    if value:
        try:
            parsed = phonenumbers.parse(value, None if value.startswith("+") else default)
            region = phonenumbers.region_code_for_number(parsed)
            if region in SUPPORTED_PHONE_REGIONS:
                return region
        except NumberParseException:
            pass
    return default


def phone_matches_other_country(phone, selected_country: str) -> bool:
    """Whether a national-format value becomes valid under another region."""
    value = str(phone or "").strip()
    if not value or value.startswith(("+", "00")):
        return False
    selected = normalize_country(selected_country)
    return any(
        region != selected and bool(normalize_phone(value, region))
        for region in SUPPORTED_PHONE_REGIONS
    )
