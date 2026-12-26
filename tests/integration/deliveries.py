"""Write a hand-made delivery, so tests can state exact inputs and expected results."""

import csv
import hashlib
import io
import json

from dataflowfoundry.contracts import BY_NAME, ENTITIES


def write_delivery(inbox, name, rows):
    folder = inbox / name
    folder.mkdir(parents=True)
    files = []
    for entity in ENTITIES:
        items = rows.get(entity.name)
        if not items:
            continue
        values = [dict(zip(entity.columns, item, strict=True)) for item in items]
        buffer = io.StringIO()
        if entity.format == "csv":
            writer = csv.DictWriter(buffer, entity.columns, lineterminator="\n")
            writer.writeheader()
            writer.writerows(values)
        else:
            buffer.write("".join(json.dumps(v) + "\n" for v in values))
        data = buffer.getvalue().encode()
        (folder / entity.filename).write_bytes(data)
        files.append({"name": entity.filename, "rows": len(items), "bytes": len(data),
                      "sha256": hashlib.sha256(data).hexdigest()})  # fmt: skip
    assert set(rows) <= set(BY_NAME)
    version = max((BY_NAME[entity].since for entity in rows), default=1)
    (folder / "manifest.json").write_text(
        json.dumps({"delivery_id": name, "contract_version": version, "files": files})
    )


def scenario(inbox):
    """Five days, two products. Expected results are worked out in test_warehouse.py."""

    def at(day, hour):
        return f"2026-01-{day:02d}T{hour:02d}:00:00Z"

    def snapshots(day, p1, p2):
        stamp = f"2026-01-{day:02d}T23:00:00Z"
        return [[f"2026-01-{day:02d}", "W1", "P1", p1, stamp],
                [f"2026-01-{day:02d}", "W1", "P2", p2, stamp]]  # fmt: skip

    def move(number, product, kind, quantity, day, hour):
        return [f"M{number}", "W1", product, kind, quantity, at(day, hour), at(day, hour)]

    def order(number, day, hour, promised, status, changed_day, changed_hour):
        return [f"O{number}", "CU1", "W1", at(day, hour), f"2026-01-{promised:02d}", status,
                "USD", at(changed_day, changed_hour)]  # fmt: skip

    def shipment(number, day, hour, promised, delivered, changed):
        return [f"SH{number}", "O1", "W1", "northline", at(day, hour),
                f"2026-01-{promised:02d}", delivered, changed]  # fmt: skip

    def product(number, price, cost, day, hour):
        return [f"P{number}", f"SKU{number}", f"Product {number}", "C1", "S1", price, cost,
                "USD", at(day, hour)]  # fmt: skip

    days = {
        1: {
            "regions": [["R1", "North", at(1, 0)]],
            "warehouses": [["W1", "Warehouse 1", "R1", "2020-01-01", at(1, 0)]],
            "suppliers": [["S1", "Supplier 1", at(1, 0)]],
            "categories": [["C1", "Tools", at(1, 0)]],
            "products": [product(1, "10.00", "4.00", 1, 0), product(2, "5.00", "2.00", 1, 0)],
            "customers": [["CU1", "Customer 1", "R1", "consumer", at(1, 0)]],
            "orders": [order(1, 1, 10, 3, "placed", 1, 10)],
            "order_items": [
                ["O1", 1, "P1", 3, "10.00", "3.00", at(1, 10)],
                ["O1", 2, "P2", 2, "5.00", "0.00", at(1, 10)],
            ],
            "inventory_movements": [
                move(1, "P1", "receipt", 10, 1, 6),
                move(2, "P2", "receipt", 1, 1, 6),
            ],
            "inventory_snapshots": snapshots(1, 10, 1),
        },
        2: {
            "products": [product(1, "12.00", "6.00", 2, 1)],
            "orders": [
                order(2, 2, 9, 4, "placed", 2, 9),
                order(3, 2, 10, 4, "cancelled", 2, 11),
                order(1, 1, 10, 3, "partially_shipped", 2, 12),
            ],
            "order_items": [
                ["O2", 1, "P1", 1, "12.00", "0.00", at(2, 9)],
                ["O3", 1, "P2", 5, "5.00", "0.00", at(2, 10)],
            ],
            "shipments": [shipment(1, 2, 12, 4, "", at(2, 12))],
            "shipment_items": [["SH1", "O1", 1, 3, at(2, 12)], ["SH1", "O1", 2, 1, at(2, 12)]],
            "inventory_movements": [
                move(3, "P1", "shipment", -3, 2, 12),
                move(4, "P2", "shipment", -1, 2, 12),
            ],
            "inventory_snapshots": snapshots(2, 7, 0),
        },
        3: {
            "orders": [order(1, 1, 10, 3, "shipped", 3, 8)],
            "shipments": [
                shipment(2, 3, 8, 4, "", at(3, 8)),
                shipment(1, 2, 12, 4, at(3, 15), at(3, 15)),
            ],
            "shipment_items": [["SH2", "O1", 2, 1, at(3, 8)]],
            "inventory_movements": [
                move(5, "P2", "receipt", 4, 3, 6),
                move(6, "P2", "shipment", -1, 3, 8),
            ],
            "inventory_snapshots": snapshots(3, 7, 3),
        },
        4: {"inventory_snapshots": snapshots(4, 7, 3)},
        5: {
            "shipments": [shipment(2, 3, 8, 4, at(5, 10), at(5, 10))],
            "returns": [["RT1", "O1", 1, 1, "9.00", "wrong_item", at(5, 12), at(5, 12)]],
            "inventory_movements": [move(7, "P1", "return", 1, 5, 12)],
            "inventory_snapshots": snapshots(5, 8, 3),
        },
    }
    for day, rows in days.items():
        write_delivery(inbox, f"2026-01-{day:02d}", rows)
    return [f"2026-01-{day:02d}" for day in days]
