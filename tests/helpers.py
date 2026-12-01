"""Shared helpers: write small CSV inputs to a temp folder."""
import csv
import os

from slotting.core import Location


def write_inputs(folder, layout, items, slots, orders):
    """layout: [(loc, aisle, bay, zone)], items: [(item, zone, locked)], slots: [(item, loc)], orders: [(id, date, item)]."""
    spec = {"layout.csv": (["location_id", "aisle", "bay", "zone"], layout),
            "items.csv": (["item", "zone", "locked"], items),
            "current_slots.csv": (["item", "location_id"], slots),
            "orders.csv": (["order_id", "order_date", "item"], orders)}
    paths = []
    for name, (header, rows) in spec.items():
        path = os.path.join(folder, name)
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(header)
            w.writerows(rows)
        paths.append(path)
    return paths


def grid(aisles, bays, zone="AMB"):
    """Return (layout rows, layout dict) for a small grid."""
    rows = [(f"A{a:02d}-B{b:02d}", a, b, zone) for a in range(1, aisles + 1) for b in range(1, bays + 1)]
    return rows, {r[0]: Location(*r) for r in rows}
