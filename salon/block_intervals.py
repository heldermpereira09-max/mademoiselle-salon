from datetime import date, datetime, time, timedelta


def full_day_interval(first_day: date, last_day: date) -> tuple[datetime, datetime]:
    """Convert an inclusive user date range to a half-open database interval."""
    return (
        datetime.combine(first_day, time.min),
        datetime.combine(last_day + timedelta(days=1), time.min),
    )


def full_day_last_inclusive_date(starts_at: datetime, ends_at: datetime) -> date:
    """Return the last civil day represented by a half-open full-day interval."""
    if ends_at > starts_at and ends_at.time() == time.min:
        return ends_at.date() - timedelta(days=1)
    return ends_at.date()


def format_block_interval(block) -> str:
    """Format a block for users without exposing full-day exclusive bounds."""
    if block.block_type == "salon_full_day":
        first = block.starts_at.strftime("%d/%m/%Y")
        last = full_day_last_inclusive_date(
            block.starts_at, block.ends_at
        ).strftime("%d/%m/%Y")
        return f"Dia inteiro · {first} a {last}"
    return (
        f"Parcial · {block.starts_at.strftime('%d/%m/%Y %H:%M')} a "
        f"{block.ends_at.strftime('%d/%m/%Y %H:%M')}"
    )
