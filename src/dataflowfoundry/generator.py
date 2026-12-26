"""Deterministic synthetic retail sources, produced by simulating one day at a time.

The same profile and seed always give the same bytes. Nothing reads the clock. Each business date
becomes one delivery folder holding the rows that the source systems would have sent that day.

Contract version 1 restocks with plain receipts. Version 2 buys through purchase orders (see
procurement.py); version 1 output is unchanged by it.
"""

import csv
import hashlib
import json
import math
import random
import shutil
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import accumulate
from pathlib import Path
from typing import Any

from dataflowfoundry.contracts import (
    BY_NAME,
    CARRIERS,
    CONTRACT_VERSION,
    ENTITIES,
    SEGMENTS,
    SUPPORTED_VERSIONS,
)
from dataflowfoundry.money import format_cents
from dataflowfoundry.procurement import Purchasing

START = date(2026, 1, 1)

Row = dict[str, Any]


@dataclass(frozen=True)
class Profile:
    name: str
    days: int
    regions: int
    warehouses: int
    suppliers: int
    categories: int
    products: int
    customers: int
    orders_per_day: int


PROFILES = {
    p.name: p
    for p in (
        Profile("fixture", 14, 2, 3, 4, 4, 20, 40, 30),
        Profile("small", 60, 4, 6, 12, 8, 150, 2_000, 80),
        Profile("standard", 150, 5, 8, 30, 12, 300, 15_000, 400),
        Profile("extended", 365, 5, 8, 40, 12, 400, 40_000, 600),
    )
}

CATEGORY_NAMES = (
    "Hand Tools", "Power Tools", "Garden", "Kitchen", "Lighting", "Storage",
    "Outdoor", "Office", "Cleaning", "Electrical", "Plumbing", "Paint",
)  # fmt: skip
REGION_NAMES = ("North", "South", "East", "West", "Central")
WEEKDAY_DEMAND = (1.0, 0.95, 0.95, 1.0, 1.15, 1.3, 1.1)


def _ts(day: date, seconds: int) -> str:
    hours, rest = divmod(seconds, 3600)
    return f"{day.isoformat()}T{hours:02d}:{rest // 60:02d}:{rest % 60:02d}Z"


class _Simulation:
    def __init__(self, profile: Profile, seed: int, contract: int) -> None:
        self.purchasing = Purchasing(self, seed) if contract >= 2 else None
        self.p = profile
        self.rng = random.Random(seed)
        self.day = START
        self.last_day = START + timedelta(days=profile.days - 1)
        # delivery date -> entity -> rows
        self.outbox: dict[date, dict[str, list[Row]]] = defaultdict(lambda: defaultdict(list))
        self.counters: dict[str, int] = defaultdict(int)
        self.stock: dict[tuple[str, str], int] = defaultdict(int)
        self.inbound: dict[date, list[tuple[str, str, int]]] = defaultdict(list)
        self.on_order: dict[tuple[str, str], int] = defaultdict(int)
        self.to_ship: dict[date, list[str]] = defaultdict(list)
        self.to_cancel: dict[date, list[str]] = defaultdict(list)
        self.to_deliver: dict[date, list[str]] = defaultdict(list)
        self.to_return: dict[date, list[tuple[str, int, int]]] = defaultdict(list)
        self.orders: dict[str, Row] = {}
        self.lines: dict[str, list[Row]] = {}
        self.remaining: dict[tuple[str, int], int] = {}
        self.shipments: dict[str, tuple[Row, list[Row]]] = {}

    # -- helpers ---------------------------------------------------------------------------
    def next_id(self, prefix: str, width: int) -> str:
        self.counters[prefix] += 1
        return f"{prefix}{self.counters[prefix]:0{width}d}"

    def emit(self, entity: str, row: Row, late_days: int = 0) -> None:
        deliver_on = min(self.day + timedelta(days=late_days), self.last_day)
        self.outbox[deliver_on][entity].append(dict(row))

    def move(self, warehouse: str, product: str, kind: str, quantity: int, seconds: int) -> None:
        self.stock[(warehouse, product)] += quantity
        when = _ts(self.day, seconds)
        self.emit(
            "inventory_movements",
            {
                "movement_id": self.next_id("M", 9),
                "warehouse_id": warehouse,
                "product_id": product,
                "movement_type": kind,
                "quantity": quantity,
                "occurred_at": when,
                "updated_at": when,
            },
        )

    # -- master data -----------------------------------------------------------------------
    def build_master_data(self) -> None:
        p, rng, stamp = self.p, self.rng, _ts(START, 0)
        self.regions = [f"R{i:02d}" for i in range(1, p.regions + 1)]
        for index, region in enumerate(self.regions):
            self.emit("regions", {"region_id": region, "region_name": REGION_NAMES[index],
                                  "updated_at": stamp})  # fmt: skip
        self.region_demand = [1.0 + 0.35 * i for i in range(p.regions)]
        self.warehouses_in: dict[str, list[str]] = defaultdict(list)
        for i in range(1, p.warehouses + 1):
            warehouse, region = f"W{i:03d}", self.regions[(i - 1) % p.regions]
            self.warehouses_in[region].append(warehouse)
            opened = date(2020, 1, 1) + timedelta(days=rng.randrange(1500))
            self.emit(
                "warehouses",
                {"warehouse_id": warehouse, "warehouse_name": f"Warehouse {i:03d}",
                 "region_id": region, "opened_on": opened.isoformat(), "updated_at": stamp},
            )  # fmt: skip
        for i in range(1, p.suppliers + 1):
            self.emit(
                "suppliers",
                {"supplier_id": f"S{i:03d}", "supplier_name": f"Supplier {i:03d}",
                 "updated_at": stamp},
            )  # fmt: skip
        for i in range(1, p.categories + 1):
            self.emit(
                "categories",
                {"category_id": f"C{i:02d}", "category_name": CATEGORY_NAMES[i - 1],
                 "updated_at": stamp},
            )  # fmt: skip

        self.products: list[Row] = []
        for i in range(1, p.products + 1):
            category = rng.randrange(p.categories) + 1
            cost = rng.randrange(150, 6000) * category // 3 + 100
            row = {
                "product_id": f"P{i:05d}",
                "sku": f"SKU-{category:02d}-{i:05d}",
                "product_name": f"{CATEGORY_NAMES[category - 1]} item {i:05d}",
                "category_id": f"C{category:02d}",
                "supplier_id": f"S{rng.randrange(p.suppliers) + 1:03d}",
                "list_price": format_cents(cost * rng.randrange(130, 220) // 100),
                "unit_cost": format_cents(cost),
                "currency": "USD",
                "updated_at": stamp,
            }
            self.products.append(row)
            self.emit("products", row)
        ranks = list(range(1, p.products + 1))
        rng.shuffle(ranks)
        weights = [1 / rank**0.8 for rank in ranks]
        self.popularity = [w / sum(weights) for w in weights]
        self.cumulative_popularity = list(accumulate(self.popularity))
        # A few products come back far more often than the rest.
        self.return_rate = {r["product_id"]: 0.35 if rng.random() < 0.05 else 0.09
                            for r in self.products}  # fmt: skip

        self.customers: dict[str, list[Row]] = defaultdict(list)
        for i in range(1, p.customers + 1):
            region = rng.choices(self.regions, weights=self.region_demand)[0]
            row = {"customer_id": f"CU{i:06d}", "customer_label": f"Customer {i:06d}",
                   "region_id": region, "segment": rng.choices(SEGMENTS, (7, 2, 1))[0],
                   "updated_at": stamp}  # fmt: skip
            self.customers[region].append(row)
            self.emit("customers", row)

        # Stock policy: reorder about four days of expected demand, with some places set too low.
        self.reorder_point: dict[tuple[str, str], int] = {}
        total_demand = sum(self.region_demand)
        for index, region in enumerate(self.regions):
            share = self.region_demand[index] / total_demand / len(self.warehouses_in[region])
            for warehouse in self.warehouses_in[region]:
                for product, popularity in zip(self.products, self.popularity, strict=True):
                    daily = p.orders_per_day * 2.2 * 2.0 * share * popularity
                    point = math.ceil(daily * 4 * rng.uniform(0.5, 1.3)) + 1
                    key = (warehouse, product["product_id"])
                    self.reorder_point[key] = point
                    self.move(*key, "receipt", point * 2, 0)

    def change_master_data(self) -> None:
        rng, offset = self.rng, (self.day - START).days
        if offset and offset % 5 == 0:
            for _ in range(max(1, self.p.products // 100)):
                row = rng.choice(self.products)
                cents = int(row["list_price"].replace(".", "")) * rng.randrange(92, 112) // 100
                row.update(list_price=format_cents(max(cents, 1)),
                           updated_at=_ts(self.day, 3600))  # fmt: skip
                self.emit("products", row)
        if offset and offset % 9 == 0:
            region = rng.choice(self.regions)
            if self.customers[region]:
                row = self.customers[region].pop(rng.randrange(len(self.customers[region])))
                new_region = rng.choice(self.regions)
                row.update(region_id=new_region, updated_at=_ts(self.day, 3600))
                self.customers[new_region].append(row)
                self.emit("customers", row)

    # -- daily activity --------------------------------------------------------------------
    def receive_stock(self) -> None:
        for warehouse, product, quantity in self.inbound.pop(self.day, []):
            self.on_order[(warehouse, product)] -= quantity
            self.move(warehouse, product, "receipt", quantity, 6 * 3600)

    def reorder_stock(self) -> None:
        for key, point in self.reorder_point.items():
            if self.stock[key] + self.on_order[key] < point:
                quantity = point * 2 + 2 - self.stock[key]
                self.on_order[key] += quantity
                arrival = self.day + timedelta(days=self.rng.randint(2, 6))
                self.inbound[arrival].append((*key, quantity))

    def place_orders(self) -> None:
        rng, p = self.rng, self.p
        season = 1 + 0.25 * math.sin(2 * math.pi * (self.day.timetuple().tm_yday - 80) / 365)
        count = round(p.orders_per_day * season * WEEKDAY_DEMAND[self.day.weekday()]
                      * rng.uniform(0.85, 1.15))  # fmt: skip
        for _ in range(count):
            region = rng.choices(self.regions, weights=self.region_demand)[0]
            if not self.customers[region]:
                region = next(r for r in self.regions if self.customers[r])
            customer = rng.choice(self.customers[region])
            when = _ts(self.day, rng.randrange(0, 18 * 3600))
            order_id = self.next_id("O", 8)
            order = {"order_id": order_id, "customer_id": customer["customer_id"],
                     "warehouse_id": rng.choice(self.warehouses_in[region]), "ordered_at": when,
                     "promised_ship_date": (self.day + timedelta(days=2)).isoformat(),
                     "status": "placed", "currency": "USD", "updated_at": when}  # fmt: skip
            self.orders[order_id] = order
            self.emit("orders", order)
            self.lines[order_id] = []
            chosen = rng.choices(range(p.products), cum_weights=self.cumulative_popularity,
                                 k=rng.choices((1, 2, 3, 4), (4, 3, 2, 1))[0])  # fmt: skip
            for number, index in enumerate(dict.fromkeys(chosen), start=1):
                product = self.products[index]
                quantity = rng.choices((1, 2, 3, 5), (5, 3, 1, 1))[0]
                price = int(product["list_price"].replace(".", ""))
                discount = price * quantity * rng.choice((5, 10, 20)) // 100 \
                    if rng.random() < 0.15 else 0  # fmt: skip
                line = {"order_id": order_id, "line_number": number,
                        "product_id": product["product_id"], "quantity": quantity,
                        "unit_price": format_cents(price),
                        "discount_amount": format_cents(discount), "updated_at": when}  # fmt: skip
                self.lines[order_id].append(line)
                self.remaining[(order_id, number)] = quantity
                self.emit("order_items", line)
            if rng.random() < 0.03:
                self.to_cancel[self.day + timedelta(days=1)].append(order_id)
            else:
                wait = rng.choices((1, 2, 3, 5), (60, 28, 8, 4))[0]
                self.to_ship[self.day + timedelta(days=wait)].append(order_id)

    def set_status(self, order_id: str, status: str, seconds: int) -> None:
        order = self.orders[order_id]
        order.update(status=status, updated_at=_ts(self.day, seconds))
        self.emit("orders", order)

    def cancel_orders(self) -> None:
        for order_id in self.to_cancel.pop(self.day, []):
            self.set_status(order_id, "cancelled", 7 * 3600)

    def ship_orders(self) -> None:
        rng = self.rng
        for order_id in self.to_ship.pop(self.day, []):
            order = self.orders[order_id]
            warehouse = order["warehouse_id"]
            picked = []
            for line in self.lines[order_id]:
                key = (order_id, line["line_number"])
                quantity = min(self.remaining[key], self.stock[(warehouse, line["product_id"])])
                if quantity > 0:
                    picked.append((line, quantity))
            if picked:
                seconds = rng.randrange(8 * 3600, 20 * 3600)
                carrier = rng.choice(CARRIERS)
                shipment = {"shipment_id": self.next_id("SH", 8), "order_id": order_id,
                            "warehouse_id": warehouse, "carrier": carrier,
                            "shipped_at": _ts(self.day, seconds),
                            "promised_delivery_date": (self.day + timedelta(days=3)).isoformat(),
                            "delivered_at": None, "updated_at": _ts(self.day, seconds)}  # fmt: skip
                self.emit("shipments", shipment)
                items = []
                for line, quantity in picked:
                    self.remaining[(order_id, line["line_number"])] -= quantity
                    item = {"shipment_id": shipment["shipment_id"], "order_id": order_id,
                            "line_number": line["line_number"], "quantity": quantity,
                            "updated_at": shipment["updated_at"]}  # fmt: skip
                    items.append(item)
                    self.emit("shipment_items", item)
                    self.move(warehouse, line["product_id"], "shipment", -quantity, seconds)
                self.shipments[shipment["shipment_id"]] = (shipment, items)
                slow = 2 if carrier == "parcelworks" else 1
                transit = rng.choices((1, 2, 3, 4, 6), (25, 35, 22, 10 * slow, 8 * slow))[0]
                self.to_deliver[self.day + timedelta(days=transit)].append(shipment["shipment_id"])
            left = sum(self.remaining[(order_id, ln["line_number"])] for ln in self.lines[order_id])
            total = sum(ln["quantity"] for ln in self.lines[order_id])
            if left:
                self.to_ship[self.day + timedelta(days=2)].append(order_id)
            status = "shipped" if not left else "partially_shipped" if left < total else "placed"
            if status != order["status"]:
                self.set_status(order_id, status, 20 * 3600)

    def deliver_shipments(self) -> None:
        rng = self.rng
        for shipment_id in self.to_deliver.pop(self.day, []):
            shipment, items = self.shipments.pop(shipment_id)
            when = _ts(self.day, rng.randrange(8 * 3600, 19 * 3600))
            shipment.update(delivered_at=when, updated_at=when)
            self.emit("shipments", shipment, late_days=2 if rng.random() < 0.03 else 0)
            for item in items:
                line = self.lines[item["order_id"]][item["line_number"] - 1]
                if rng.random() < self.return_rate[line["product_id"]]:
                    due = self.day + timedelta(days=rng.randint(1, 7))
                    quantity = rng.randint(1, item["quantity"])
                    self.to_return[due].append((item["order_id"], item["line_number"], quantity))

    def accept_returns(self) -> None:
        rng = self.rng
        for order_id, number, quantity in self.to_return.pop(self.day, []):
            line = self.lines[order_id][number - 1]
            net = int(line["unit_price"].replace(".", "")) * line["quantity"] \
                - int(line["discount_amount"].replace(".", ""))  # fmt: skip
            seconds = rng.randrange(19 * 3600, 22 * 3600)
            reason = rng.choices(
                ("damaged", "wrong_item", "not_as_described", "no_longer_wanted"), (3, 1, 2, 4)
            )[0]
            self.emit(
                "returns",
                {"return_id": self.next_id("RT", 7), "order_id": order_id, "line_number": number,
                 "quantity": quantity,
                 "refund_amount": format_cents(net * quantity // line["quantity"]),
                 "reason": reason, "returned_at": _ts(self.day, seconds),
                 "updated_at": _ts(self.day, seconds)},
                late_days=rng.randint(1, 3) if rng.random() < 0.2 else 0,
            )  # fmt: skip
            if reason != "damaged":
                warehouse = self.orders[order_id]["warehouse_id"]
                self.move(warehouse, line["product_id"], "return", quantity, seconds)

    def shrink_stock(self) -> None:
        for _ in range(max(1, self.p.warehouses // 3)):
            key = self.rng.choice(list(self.reorder_point))
            if self.stock[key] > 0:
                lost = self.rng.randint(1, min(3, self.stock[key]))
                self.move(*key, "adjustment", -lost, 22 * 3600)

    def snapshot_stock(self) -> None:
        stamp, day = _ts(self.day, 86_399), self.day.isoformat()
        for warehouse, product in self.reorder_point:
            self.emit("inventory_snapshots", {
                "snapshot_date": day, "warehouse_id": warehouse, "product_id": product,
                "on_hand": self.stock[(warehouse, product)], "updated_at": stamp})  # fmt: skip

    def run_day(self) -> None:
        if self.day == START:
            self.build_master_data()
        else:
            self.change_master_data()
        if self.purchasing:
            self.purchasing.advance()
        self.receive_stock()
        self.cancel_orders()
        self.ship_orders()
        self.place_orders()
        self.deliver_shipments()
        self.accept_returns()
        self.shrink_stock()
        if self.purchasing:
            self.purchasing.reorder()
        else:
            self.reorder_stock()
        self.snapshot_stock()


def _add_defects(rng: random.Random, day: str, rows: dict[str, list[Row]]) -> list[Row]:
    """Append deliberately invalid rows. Valid rows are never altered or removed."""
    truth: list[Row] = []
    serial = 0
    originals = {name: list(items) for name, items in rows.items()}

    def inject(entity: str, kind: str, **changes: Any) -> None:
        nonlocal serial
        valid = originals.get(entity)
        if not valid:
            return
        source = rows[entity]
        for _ in range(max(1, len(valid) // 1000)):
            serial += 1
            row = dict(rng.choice(valid))  # never copy another defect
            for name, value in changes.items():
                row[name] = value.format(n=serial, day=day) if isinstance(value, str) else value
            source.insert(rng.randrange(len(source) + 1), row)
            key = [str(row[k]) for k in BY_NAME[entity].key]
            truth.append({"delivery_id": day, "entity": entity, "kind": kind, "key": key})

    bad_order = "OX{day}-{n}"
    inject("orders", "missing_required", order_id=bad_order, customer_id="")
    inject("orders", "bad_timestamp", order_id=bad_order, ordered_at="2026-13-40T99:00:00Z")
    inject("orders", "unknown_enum", order_id=bad_order, status="teleported")
    inject("order_items", "bad_money", line_number=901, unit_price="12.3.4")
    inject("order_items", "negative_quantity", line_number=902, quantity=-3)
    inject("order_items", "unknown_reference", line_number=903, product_id="P999999")
    inject("order_items", "duplicate_row")
    inject("shipments", "delivered_before_shipped", shipment_id="SHX{day}-{n}",
           delivered_at="2000-01-01T00:00:00Z")  # fmt: skip
    # Procurement comes last: with no such rows nothing is drawn, so version 1 is unchanged.
    inject("purchase_order_lines", "cancelled_exceeds_ordered", line_number=901,
           cancelled_quantity=1_000_000)  # fmt: skip
    inject("purchase_order_lines", "unknown_reference", line_number=902, product_id="P999999")
    inject("inbound_shipments", "received_before_dispatched", inbound_id="INX{day}-{n}",
           received_at="2000-01-01T00:00:00Z")  # fmt: skip
    inject("inbound_shipment_items", "unknown_reference", line_number=903)
    inject("inbound_shipment_items", "negative_quantity", line_number=904, quantity=-2)
    inject("inbound_shipment_items", "duplicate_row")
    return truth


def _write_delivery(
    folder: Path, profile: Profile, seed: int, contract: int, rows: dict[str, list[Row]]
) -> int:
    building = folder.with_name(f".building-{folder.name}")
    building.mkdir()
    files, total = [], 0
    for entity in ENTITIES:
        items = rows.get(entity.name)
        if not items:
            continue
        path = building / entity.filename
        with path.open("w", encoding="utf-8", newline="") as handle:
            if entity.format == "csv":
                writer = csv.DictWriter(handle, entity.columns, lineterminator="\n")
                writer.writeheader()
                writer.writerows(items)
            else:
                for row in items:
                    ordered = {name: row[name] for name in entity.columns}
                    handle.write(json.dumps(ordered, separators=(",", ":")) + "\n")
        data = path.read_bytes()
        files.append({"name": entity.filename, "rows": len(items), "bytes": len(data),
                      "sha256": hashlib.sha256(data).hexdigest()})  # fmt: skip
        total += len(items)
    manifest = {"delivery_id": folder.name, "contract_version": contract,
                "generator_version": contract, "profile": profile.name, "seed": seed,
                "files": files}  # fmt: skip
    (building / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", newline="\n")
    building.rename(folder)  # a delivery appears complete or not at all
    return total


def generate(
    root: Path,
    profile: Profile,
    seed: int,
    *,
    defects: bool = False,
    contract: int = CONTRACT_VERSION,
) -> dict[str, int]:
    if contract not in SUPPORTED_VERSIONS:
        raise ValueError(f"unknown contract version {contract}")
    root.mkdir(parents=True, exist_ok=True)
    if any(root.iterdir()):
        raise FileExistsError(f"{root} is not empty; choose a new folder")
    simulation = _Simulation(profile, seed, contract)
    defect_rng = random.Random(seed + 1)
    truth: list[Row] = []
    total = 0
    for offset in range(profile.days):
        simulation.day = START + timedelta(days=offset)
        simulation.run_day()
        rows = simulation.outbox.pop(simulation.day)
        name = simulation.day.isoformat()
        if defects:
            truth += _add_defects(defect_rng, name, rows)
        total += _write_delivery(root / name, profile, seed, contract, rows)
    for leftover in root.glob(".building-*"):
        shutil.rmtree(leftover)
    if defects:
        (root / "_truth").mkdir()
        (root / "_truth" / "defects.json").write_text(json.dumps(truth, indent=1), newline="\n")
    return {"deliveries": profile.days, "rows": total, "defects": len(truth)}
