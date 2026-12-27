"""Simulated purchasing: what was ordered from each supplier and what actually arrived.

Replaces the generator's plain restocking from contract version 2, so every stock receipt after the
opening stock is explained by an inbound shipment against a purchase order. It has its own random
stream and never reads the clock.

Each supplier has its own quoted lead time and reliability. Business exceptions (late, early,
partial, short, over, cancelled, revised, redirected, corrected, unconfirmed) are valid records, not
defects.
"""

import math
import random
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from functools import partial
from typing import Any, Protocol

Row = dict[str, Any]
Place = tuple[str, str]  # warehouse, product

# Time of day of each kind of change, so two versions of one record never share a timestamp.
_REDIRECT, _CANCEL, _REVISE, _DISPATCH, _ARRIVE, _CLOSE, _ORDER, _CORRECT = (
    2 * 3600, 3 * 3600, 4 * 3600, 5 * 3600, 6 * 3600, 7 * 3600, 21 * 3600, 12 * 3600,
)  # fmt: skip


class World(Protocol):
    """What purchasing needs from the retail simulation."""

    day: date
    products: list[Row]
    warehouses_in: dict[str, list[str]]
    stock: dict[Place, int]
    on_order: dict[Place, int]
    reorder_point: dict[Place, int]

    def emit(self, entity: str, row: Row, late_days: int = 0) -> None: ...

    def move(
        self, warehouse: str, product: str, kind: str, quantity: int, seconds: int
    ) -> None: ...


@dataclass(frozen=True)
class _Supplier:
    quoted_days: int
    delay_chance: float
    split_chance: float


@dataclass
class _Line:
    row: Row
    open: int  # committed and not yet arrived; counts towards stock on order


def _ts(day: date, seconds: int) -> str:
    hours, rest = divmod(seconds, 3600)
    return f"{day.isoformat()}T{hours:02d}:{rest // 60:02d}:{rest % 60:02d}Z"


class Purchasing:
    def __init__(self, world: World, seed: int) -> None:
        self.world = world
        self.rng = random.Random(seed + 2)
        self.suppliers: dict[str, _Supplier] = {}
        self.events: dict[date, list[tuple[int, int, Callable[[], None]]]] = defaultdict(list)
        self.orders: dict[str, Row] = {}
        self.lines: dict[str, list[_Line]] = {}
        self.sequence = self.order_count = self.inbound_count = 0

    def _at(self, day: date, seconds: int, action: Callable[[], None]) -> None:
        self.sequence += 1
        self.events[day].append((seconds, self.sequence, action))

    def advance(self) -> None:
        """Everything that happens today to orders placed earlier."""
        for _, _, action in sorted(self.events.pop(self.world.day, []), key=lambda e: e[:2]):
            action()

    def _supplier(self, supplier_id: str) -> _Supplier:
        if supplier_id not in self.suppliers:
            own = random.Random(f"{supplier_id}:{self.rng.random()}")
            self.suppliers[supplier_id] = _Supplier(
                own.randint(2, 9), own.uniform(0.05, 0.4), own.uniform(0.05, 0.25)
            )
        return self.suppliers[supplier_id]

    # -- placing orders ----------------------------------------------------------------------
    def reorder(self) -> None:
        world = self.world
        supplier_of = {p["product_id"]: p["supplier_id"] for p in world.products}
        needed: dict[tuple[str, str], list[tuple[str, int]]] = defaultdict(list)
        for (warehouse, product), point in world.reorder_point.items():
            place = (warehouse, product)
            if world.stock[place] + world.on_order[place] < point:
                needed[(warehouse, supplier_of[product])].append(
                    (product, point * 2 + 2 - world.stock[place])
                )
        for (warehouse, supplier_id), wanted in needed.items():
            self._place(warehouse, supplier_id, wanted)

    def _place(self, warehouse: str, supplier_id: str, wanted: list[tuple[str, int]]) -> None:
        world, rng, supplier = self.world, self.rng, self._supplier(supplier_id)
        today = world.day
        self.order_count += 1
        po_id = f"PO{self.order_count:07d}"
        stamp = _ts(today, _ORDER)
        order = {"po_id": po_id, "supplier_id": supplier_id, "warehouse_id": warehouse,
                 "ordered_at": stamp, "status": "open", "updated_at": stamp}  # fmt: skip
        self.orders[po_id] = order
        world.emit("purchase_orders", order)
        expected = today + timedelta(days=supplier.quoted_days)
        lines = []
        for number, (product, quantity) in enumerate(wanted, start=1):
            row = {"po_id": po_id, "line_number": number, "product_id": product,
                   "ordered_quantity": quantity, "cancelled_quantity": 0,
                   "expected_date": expected.isoformat(), "updated_at": stamp}  # fmt: skip
            world.emit("purchase_order_lines", row)
            world.on_order[(warehouse, product)] += quantity
            lines.append(_Line(row, quantity))
        self.lines[po_id] = lines
        tomorrow = today + timedelta(days=1)
        if rng.random() < 0.01:
            self._at(tomorrow, _CANCEL, partial(self._cancel_order, po_id))
            return
        others = next(w for w in world.warehouses_in.values() if warehouse in w)
        if len(others) > 1 and rng.random() < 0.02:
            target = rng.choice([w for w in others if w != warehouse])
            self._at(tomorrow, _REDIRECT, partial(self._redirect, po_id, target))
        self._plan(po_id, supplier, expected)

    def _plan(self, po_id: str, supplier: _Supplier, expected: date) -> None:
        """Decide now what will arrive when; the events reveal it day by day."""
        rng, today = self.rng, self.world.day
        tomorrow = today + timedelta(days=1)
        # Suppliers are later in the busy season.
        season = 1 + 0.3 * math.sin(2 * math.pi * (today.timetuple().tm_yday - 80) / 365)
        arrival = expected
        if rng.random() < supplier.delay_chance * season:
            arrival = expected + timedelta(days=rng.randint(1, 7))
            if rng.random() < 0.6:
                self._at(
                    expected - timedelta(days=1), _REVISE, partial(self._revise, po_id, arrival)
                )
        elif rng.random() < 0.1:
            arrival = expected - timedelta(days=1)
        arrival = max(arrival, tomorrow)
        second = arrival + timedelta(days=rng.randint(1, 5))
        split = rng.random() < supplier.split_chance
        first_part: list[tuple[int, int]] = []  # line number, quantity
        second_part: list[tuple[int, int]] = []
        for line in self.lines[po_id]:
            number, quantity = line.row["line_number"], line.row["ordered_quantity"]
            if quantity > 1 and rng.random() < 0.03:
                cancelled = rng.randint(1, max(1, quantity // 3))
                self._at(tomorrow, _CANCEL, partial(self._cancel_part, po_id, number, cancelled))
                quantity -= cancelled
            luck = rng.random()
            if luck < 0.04:
                quantity -= rng.randint(1, max(1, quantity // 4))  # short
            elif luck < 0.06:
                quantity += rng.randint(1, 3)  # over
            if quantity <= 0:
                continue
            if split and quantity > 1:
                now = max(1, quantity * rng.randint(40, 80) // 100)
                first_part.append((number, now))
                second_part.append((number, quantity - now))
            else:
                first_part.append((number, quantity))
        last = arrival
        for day, part in ((arrival, first_part), (second, second_part)):
            if part:
                last = day
                leaves = max(tomorrow, day - timedelta(days=rng.randint(1, 2)))
                self._at(leaves, _DISPATCH, partial(self._dispatch, po_id, part, day))
        self._at(last, _CLOSE, partial(self._close, po_id))

    # -- what happens later ------------------------------------------------------------------
    def _change_order(self, po_id: str, seconds: int, **changes: str) -> None:
        order = self.orders[po_id]
        order.update(changes, updated_at=_ts(self.world.day, seconds))
        self.world.emit("purchase_orders", order)

    def _change_line(self, line: _Line, seconds: int, **changes: Any) -> None:
        line.row.update(changes, updated_at=_ts(self.world.day, seconds))
        self.world.emit("purchase_order_lines", line.row)

    def _release(self, po_id: str, line: _Line, quantity: int) -> None:
        """Take `quantity` off what is still awaited."""
        quantity = min(quantity, line.open)
        line.open -= quantity
        place = (self.orders[po_id]["warehouse_id"], line.row["product_id"])
        self.world.on_order[place] -= quantity

    def _cancel_order(self, po_id: str) -> None:
        for line in self.lines[po_id]:
            self._release(po_id, line, line.open)
            self._change_line(line, _CANCEL, cancelled_quantity=line.row["ordered_quantity"])
        self._change_order(po_id, _CANCEL, status="cancelled")

    def _cancel_part(self, po_id: str, number: int, quantity: int) -> None:
        line = self.lines[po_id][number - 1]
        self._release(po_id, line, quantity)
        self._change_line(line, _CANCEL, cancelled_quantity=quantity)

    def _redirect(self, po_id: str, warehouse: str) -> None:
        old = self.orders[po_id]["warehouse_id"]
        for line in self.lines[po_id]:
            product = line.row["product_id"]
            self.world.on_order[(old, product)] -= line.open
            self.world.on_order[(warehouse, product)] += line.open
        self._change_order(po_id, _REDIRECT, warehouse_id=warehouse)

    def _revise(self, po_id: str, arrival: date) -> None:
        for line in self.lines[po_id]:
            self._change_line(line, _REVISE, expected_date=arrival.isoformat())

    def _dispatch(self, po_id: str, part: list[tuple[int, int]], arrives: date) -> None:
        rng, world = self.rng, self.world
        self.inbound_count += 1
        inbound_id = f"IN{self.inbound_count:07d}"
        stamp = _ts(world.day, _DISPATCH)
        header = {"inbound_id": inbound_id, "po_id": po_id,
                  "warehouse_id": self.orders[po_id]["warehouse_id"], "dispatched_at": stamp,
                  "received_at": None, "updated_at": stamp}  # fmt: skip
        world.emit("inbound_shipments", header)
        for number, quantity in part:
            item = {"inbound_id": inbound_id, "po_id": po_id, "line_number": number,
                    "quantity": quantity, "updated_at": stamp}  # fmt: skip
            if rng.random() < 0.01:  # keyed wrongly; corrected the day after it arrives
                item["quantity"] = quantity + rng.randint(1, 2)
                self._at(arrives + timedelta(days=1), _CORRECT,
                         partial(self._correct, item, quantity))  # fmt: skip
            world.emit("inbound_shipment_items", item)
        self._at(arrives, _ARRIVE, partial(self._arrive, header, part))

    def _arrive(self, header: Row, part: list[tuple[int, int]]) -> None:
        world, po_id = self.world, header["po_id"]
        for number, quantity in part:
            line = self.lines[po_id][number - 1]
            self._release(po_id, line, quantity)
            world.move(header["warehouse_id"], line.row["product_id"], "receipt", quantity, _ARRIVE)
        # A few arrivals are never confirmed: the stock is there, the paperwork is not.
        if self.rng.random() >= 0.01:
            stamp = _ts(world.day, _ARRIVE)
            header = dict(header, received_at=stamp, updated_at=stamp)
            world.emit("inbound_shipments", header,
                       late_days=2 if self.rng.random() < 0.03 else 0)  # fmt: skip

    def _correct(self, item: Row, quantity: int) -> None:
        stamp = _ts(self.world.day, _CORRECT)
        self.world.emit("inbound_shipment_items", dict(item, quantity=quantity, updated_at=stamp))

    def _close(self, po_id: str) -> None:
        for line in self.lines[po_id]:
            self._release(po_id, line, line.open)  # short lines stop being awaited
        self._change_order(po_id, _CLOSE, status="closed")
