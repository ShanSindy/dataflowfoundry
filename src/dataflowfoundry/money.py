"""Money is an integer number of cents inside the platform."""

import re

# Digits, a point and exactly two decimals. No signs, separators or exponents.
_AMOUNT = re.compile(r"\d{1,12}\.\d{2}")


def format_cents(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def parse_cents(text: str) -> int:
    if not _AMOUNT.fullmatch(text):
        raise ValueError("not an amount with two decimals")
    return int(text.replace(".", ""))
