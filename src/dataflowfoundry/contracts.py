"""Source contracts: what each delivered file must contain.

The generator writes to these contracts and the validator enforces them, so they are the single
description of the source schema. Column order is part of the contract for CSV headers.
"""

from dataclasses import dataclass

CONTRACT_VERSION = 1


@dataclass(frozen=True)
class Field:
    name: str
    type: str  # id | text | int | money | date | timestamp | enum | currency
    nullable: bool = False
    references: str | None = None  # entity whose single key this must match
    choices: tuple[str, ...] = ()
    minimum: int | None = None  # for int and money (money in cents)
    description: str = ""


@dataclass(frozen=True)
class Entity:
    name: str
    key: tuple[str, ...]
    fields: tuple[Field, ...]
    format: str = "csv"  # csv | jsonl

    @property
    def filename(self) -> str:
        return f"{self.name}.{self.format}"

    @property
    def columns(self) -> tuple[str, ...]:
        return tuple(f.name for f in self.fields)


def _id(name: str, references: str | None = None, description: str = "") -> Field:
    return Field(name, "id", references=references, description=description)


UPDATED_AT = Field("updated_at", "timestamp", description="When the source last changed the row")
CURRENCY = Field("currency", "currency", description="ISO 4217; only USD in this release")

ORDER_STATUSES = ("placed", "partially_shipped", "shipped", "cancelled")
MOVEMENT_TYPES = ("receipt", "shipment", "return", "adjustment")
RETURN_REASONS = ("damaged", "wrong_item", "not_as_described", "no_longer_wanted")
CARRIERS = ("northline", "bluefreight", "parcelworks")
SEGMENTS = ("consumer", "small_business", "corporate")

# Order matters: an entity may only reference entities listed before it.
ENTITIES: tuple[Entity, ...] = (
    Entity("regions", ("region_id",), (_id("region_id"), Field("region_name", "text"), UPDATED_AT)),
    Entity(
        "warehouses",
        ("warehouse_id",),
        (
            _id("warehouse_id"),
            Field("warehouse_name", "text"),
            _id("region_id", "regions"),
            Field("opened_on", "date"),
            UPDATED_AT,
        ),
    ),
    Entity(
        "suppliers",
        ("supplier_id",),
        (_id("supplier_id"), Field("supplier_name", "text"), UPDATED_AT),
    ),
    Entity(
        "categories",
        ("category_id",),
        (_id("category_id"), Field("category_name", "text"), UPDATED_AT),
    ),
    Entity(
        "products",
        ("product_id",),
        (
            _id("product_id"),
            Field("sku", "text"),
            Field("product_name", "text"),
            _id("category_id", "categories"),
            _id("supplier_id", "suppliers"),
            Field("list_price", "money", minimum=1),
            Field("unit_cost", "money", minimum=1),
            CURRENCY,
            UPDATED_AT,
        ),
    ),
    Entity(
        "customers",
        ("customer_id",),
        (
            _id("customer_id"),
            Field("customer_label", "text", description="Invented label, not a person's name"),
            _id("region_id", "regions"),
            Field("segment", "enum", choices=SEGMENTS),
            UPDATED_AT,
        ),
    ),
    Entity(
        "orders",
        ("order_id",),
        (
            _id("order_id"),
            _id("customer_id", "customers"),
            _id("warehouse_id", "warehouses"),
            Field("ordered_at", "timestamp"),
            Field("promised_ship_date", "date"),
            Field("status", "enum", choices=ORDER_STATUSES),
            CURRENCY,
            UPDATED_AT,
        ),
    ),
    Entity(
        "order_items",
        ("order_id", "line_number"),
        (
            _id("order_id", "orders"),
            Field("line_number", "int", minimum=1),
            _id("product_id", "products"),
            Field("quantity", "int", minimum=1),
            Field("unit_price", "money", minimum=0),
            Field("discount_amount", "money", minimum=0, description="Discount on the whole line"),
            UPDATED_AT,
        ),
    ),
    Entity(
        "shipments",
        ("shipment_id",),
        (
            _id("shipment_id"),
            _id("order_id", "orders"),
            _id("warehouse_id", "warehouses"),
            Field("carrier", "enum", choices=CARRIERS),
            Field("shipped_at", "timestamp"),
            Field("promised_delivery_date", "date"),
            Field("delivered_at", "timestamp", nullable=True),
            UPDATED_AT,
        ),
    ),
    Entity(
        "shipment_items",
        ("shipment_id", "line_number"),
        (
            _id("shipment_id", "shipments"),
            _id("order_id", "orders"),
            Field("line_number", "int", minimum=1),
            Field("quantity", "int", minimum=1),
            UPDATED_AT,
        ),
    ),
    Entity(
        "returns",
        ("return_id",),
        (
            _id("return_id"),
            _id("order_id", "orders"),
            Field("line_number", "int", minimum=1),
            Field("quantity", "int", minimum=1),
            Field("refund_amount", "money", minimum=0),
            Field("reason", "enum", choices=RETURN_REASONS),
            Field("returned_at", "timestamp"),
            UPDATED_AT,
        ),
        format="jsonl",
    ),
    Entity(
        "inventory_movements",
        ("movement_id",),
        (
            _id("movement_id"),
            _id("warehouse_id", "warehouses"),
            _id("product_id", "products"),
            Field("movement_type", "enum", choices=MOVEMENT_TYPES),
            Field("quantity", "int", description="Signed: positive adds stock"),
            Field("occurred_at", "timestamp"),
            UPDATED_AT,
        ),
        format="jsonl",
    ),
    Entity(
        "inventory_snapshots",
        ("snapshot_date", "warehouse_id", "product_id"),
        (
            Field("snapshot_date", "date", description="Stock at the end of this UTC date"),
            _id("warehouse_id", "warehouses"),
            _id("product_id", "products"),
            Field("on_hand", "int", minimum=0),
            UPDATED_AT,
        ),
    ),
)

BY_NAME = {entity.name: entity for entity in ENTITIES}
