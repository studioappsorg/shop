"""Money is whole cents (whole yen) everywhere, and only words and figures at the edges."""

from __future__ import annotations

WHOLE = frozenset({"JPY"})
MARKS = {"AUD": "$", "NZD": "$", "USD": "$", "CAD": "$", "SGD": "$", "HKD": "$", "GBP": "£", "EUR": "€", "JPY": "¥"}


def words(amount: int, currency: str, code: bool = True) -> str:
    """$49 AUD. Without the code: $49."""
    currency = currency.upper()
    mark = MARKS.get(currency, "")
    figure = f"{mark}{amount:,}" if currency in WHOLE else f"{mark}{amount / 100:,.2f}".removesuffix(".00")
    return f"{figure} {currency}" if code or not mark else figure


def figure(amount: int, currency: str) -> str:
    """For other apps: "79.00"."""
    return str(amount) if currency.upper() in WHOLE else f"{amount // 100}.{amount % 100:02d}"


def share(total: int, parts: list[int]) -> list[int]:
    """Split an amount in proportion to `parts`, to the cent: the shares always add up to it."""
    whole = sum(parts)
    if whole <= 0:
        return [0 for _ in parts]
    shares = [total * p // whole for p in parts]
    left = total - sum(shares)
    for n in sorted(range(len(parts)), key=lambda i: -(total * parts[i] % whole))[:left]:
        shares[n] += 1
    return shares


def tax_in(total: int, rate: float) -> int:
    """The part of a total that's tax, when prices include it."""
    return round(total * rate / (100 + rate)) if rate > 0 else 0
