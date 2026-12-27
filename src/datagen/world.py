"""The fictional distributor's suppliers, catalogues and price agreements."""

import random
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from invoice_desk.domain.models import Clause, Contract, Supplier

ITEMS_PER_SUPPLIER = 14
_ITEMS_PER_PAGE = 5

# name, SKU prefix, products, variants
_SUPPLIERS = (
    ("Acme Valves", "AV", ("Ball valve", "Gate valve", "Check valve"), "DN15 DN20 DN25 DN32 DN40"),
    (
        "Borealis Fasteners",
        "BF",
        ("Hex bolt box", "Anchor kit", "Lock nut box"),
        "M6 M8 M10 M12 M16",
    ),
    (
        "Cobalt Hydraulics",
        "CH",
        ("Hose assembly", "Seal kit", "Coupling"),
        "1/4in 3/8in 1/2in 3/4in 1in",
    ),
    ("Driftwood Packaging", "DP", ("Carton pack", "Pallet wrap", "Edge guard"), "S M L XL XXL"),
    ("Ember Electrical", "EE", ("Breaker", "Contactor", "Terminal block"), "10A 16A 25A 32A 40A"),
    (
        "Fernhill Bearings",
        "FB",
        ("Ball bearing", "Roller bearing", "Housing"),
        "20mm 25mm 30mm 35mm 40mm",
    ),
    ("Granite Tools", "GT", ("Drill bit set", "Socket set", "Cutting disc"), "A1 A2 B1 B2 C1"),
    ("Harbor Safety Supply", "HS", ("Work gloves", "Safety vest", "Boots"), "S M L XL XXL"),
    ("Ironbridge Pumps", "IP", ("Impeller", "Pump gasket", "Shaft sleeve"), "P10 P20 P30 P40 P50"),
    ("Juniper Lighting", "JL", ("LED panel", "Floodlight", "Tube light"), "10W 20W 30W 50W 80W"),
)


@dataclass(frozen=True)
class CatalogItem:
    sku: str
    description: str
    contract_price: Decimal
    superseded_price: Decimal


@dataclass(frozen=True)
class World:
    suppliers: tuple[Supplier, ...]
    catalog: dict[str, tuple[CatalogItem, ...]]
    contracts: dict[str, Contract]


def scale_price(price: Decimal, percent: int) -> Decimal:
    """Raise a price by a whole percentage, rounded to cents."""
    return (price * (100 + percent) / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)


def build_world(rng: random.Random) -> World:
    suppliers, catalog, contracts = [], {}, {}
    for number, (name, prefix, products, variants) in enumerate(_SUPPLIERS, start=1):
        supplier = Supplier(supplier_id=f"SUP-{number:02d}", name=name)
        items = _build_catalog(rng, prefix, products, variants.split())
        suppliers.append(supplier)
        catalog[supplier.supplier_id] = items
        contracts[supplier.supplier_id] = _build_contract(rng, supplier, items)
    return World(tuple(suppliers), catalog, contracts)


def _build_catalog(
    rng: random.Random, prefix: str, products: tuple[str, ...], variants: list[str]
) -> tuple[CatalogItem, ...]:
    descriptions = [f"{product} {variant}" for product in products for variant in variants]
    # Catalogue numbers stay below 5000; substitutes and unrequested items use higher ones.
    numbers = sorted(rng.sample(range(1000, 5000), ITEMS_PER_SUPPLIER))
    items = []
    for number, description in zip(
        numbers, rng.sample(descriptions, ITEMS_PER_SUPPLIER), strict=True
    ):
        price = Decimal(rng.randint(500, 24000)) / 100
        items.append(
            CatalogItem(
                sku=f"{prefix}-{number}",
                description=description,
                contract_price=price.quantize(Decimal("0.01")),
                superseded_price=scale_price(price, rng.randint(4, 15)),
            )
        )
    return tuple(items)


def _build_contract(
    rng: random.Random, supplier: Supplier, items: tuple[CatalogItem, ...]
) -> Contract:
    effective_on = date(2026, 1, 5) + timedelta(days=rng.randint(0, 45))
    clauses = [
        Clause(page=1, text=f"Supply agreement between Northgate Supply Co. and {supplier.name}."),
        Clause(
            page=1,
            text="Units rejected as damaged on receipt are not payable. "
            "Price changes and substitute items require written acceptance by the buyer.",
        ),
    ]
    for index, item in enumerate(items):
        clauses.append(
            Clause(
                page=2 + index // _ITEMS_PER_PAGE,
                text=f"{item.sku} {item.description}: unit price USD {item.contract_price}, "
                f"effective {effective_on.isoformat()}. "
                f"Replaces the previous unit price of USD {item.superseded_price}.",
            )
        )
    return Contract(
        contract_id=f"CTR-{supplier.supplier_id[4:]}-2026",
        supplier_id=supplier.supplier_id,
        effective_on=effective_on,
        clauses=tuple(clauses),
    )
