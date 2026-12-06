"""Money rules shared by live orders and the demo data generator: VAT, marketplace
commission and the ingredient cost of an order line."""

from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal

from pos_api.stock import portion_multiplier

# Restaurant food and soft drinks in Turkey: VAT is included in menu prices.
VAT_RATE = Decimal("0.10")

# Share of the order total kept by the marketplace an order came from (demo values).
COMMISSION_RATES = {
    "yemeksepeti": Decimal("0.18"),
    "getir": Decimal("0.16"),
    "trendyol": Decimal("0.15"),
}


def q2(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def vat_in(total: Decimal) -> Decimal:
    """The VAT contained in a VAT-inclusive total."""
    return q2(total * VAT_RATE / (1 + VAT_RATE))


def commission_on(total: Decimal, source: str) -> Decimal:
    return q2(total * COMMISSION_RATES.get(source, Decimal(0)))


def unit_cost(recipe: Iterable[tuple[Decimal, Decimal]], modifier_names: Iterable[str]) -> Decimal:
    """Ingredient cost of one unit: sum of (quantity per portion x ingredient unit cost),
    scaled by portion modifiers ('1.5 Portion')."""
    base = sum((qty * cost for qty, cost in recipe), Decimal(0))
    return q2(base * portion_multiplier(modifier_names))
