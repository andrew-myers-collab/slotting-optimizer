"""Data loading, geometry, the train/holdout split, and checks SLT001 to SLT007."""
import csv
import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

ZONES = ("AMB", "COLD")


class InputError(Exception):
    """Bad input or failed validation. The CLI exits with code 2."""


@dataclass(frozen=True)
class Params:
    pitch: int = 400
    bay: int = 120
    front: int = 300


@dataclass(frozen=True)
class Location:
    loc_id: str
    aisle: int
    bay: int
    zone: str


@dataclass
class Data:
    layout: dict      # loc_id -> Location
    items: dict       # item -> (zone, locked)
    slot_rows: list   # [(item, loc_id)]
    order_rows: list  # [(order_id, order_date, item)]


@dataclass(frozen=True)
class Finding:
    code: str
    level: str  # ERROR or WARNING
    message: str

    def __str__(self):
        return f"{self.code} {self.level}: {self.message}"


@dataclass
class CheckResult:
    findings: list
    slots: dict        # item -> loc_id, valid rows only
    unknown_lines: int

    @property
    def errors(self):
        return [f for f in self.findings if f.level == "ERROR"]


# ---------- geometry ----------

def coord(loc, params):
    """Return (x, y) in cm for a Location."""
    return (loc.aisle - 1) * params.pitch, params.front + (loc.bay - 1) * params.bay


def route_distance(points, pitch):
    """Return the return-routing distance in cm for points given as (aisle, y)."""
    deepest = {}
    for aisle, y in points:
        if y > deepest.get(aisle, -1):
            deepest[aisle] = y
    if not deepest:
        return 0
    return 2 * (max(deepest) - 1) * pitch + 2 * sum(deepest.values())


def order_distance(items, slots, layout, params):
    """Return the route distance of one order. Items without a valid location are ignored."""
    points = []
    for item in set(items):
        loc = layout.get(slots.get(item))
        if loc:
            points.append((loc.aisle, coord(loc, params)[1]))
    return route_distance(points, params.pitch)


def dock_key(loc, params):
    """Sort key for 'nearest to the dock': (x + y, aisle, bay)."""
    x, y = coord(loc, params)
    return (x + y, loc.aisle, loc.bay)


# ---------- loading ----------

def _read(path, cols):
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            missing = [c for c in cols if c not in (reader.fieldnames or [])]
            if missing:
                raise InputError(f"{path}: missing column(s): {', '.join(missing)}")
            return [(n, {c: (row[c] or "").strip() for c in cols}) for n, row in enumerate(reader, 2)]
    except OSError as exc:
        raise InputError(f"{path}: {exc}") from exc


def _int(path, line, value):
    try:
        n = int(value)
    except ValueError:
        raise InputError(f"{path} line {line}: '{value}' is not an integer") from None
    if n < 1:
        raise InputError(f"{path} line {line}: '{value}' must be 1 or more")
    return n


def _zone(path, line, value):
    if value not in ZONES:
        raise InputError(f"{path} line {line}: zone '{value}' is not AMB or COLD")
    return value


def load(layout_path, items_path, slots_path, orders_path):
    layout = {}
    for n, r in _read(layout_path, ["location_id", "aisle", "bay", "zone"]):
        if r["location_id"] in layout:
            raise InputError(f"{layout_path} line {n}: duplicate location {r['location_id']}")
        layout[r["location_id"]] = Location(r["location_id"], _int(layout_path, n, r["aisle"]),
                                            _int(layout_path, n, r["bay"]), _zone(layout_path, n, r["zone"]))
    items = {}
    for n, r in _read(items_path, ["item", "zone", "locked"]):
        if r["item"] in items:
            raise InputError(f"{items_path} line {n}: duplicate item {r['item']}")
        if r["locked"] not in ("0", "1"):
            raise InputError(f"{items_path} line {n}: locked must be 0 or 1")
        items[r["item"]] = (_zone(items_path, n, r["zone"]), r["locked"] == "1")
    slot_rows = []
    seen = set()
    for n, r in _read(slots_path, ["item", "location_id"]):
        if r["item"] not in items:
            raise InputError(f"{slots_path} line {n}: item {r['item']} is not in items.csv")
        if r["item"] in seen:
            raise InputError(f"{slots_path} line {n}: item {r['item']} has more than one row")
        seen.add(r["item"])
        slot_rows.append((r["item"], r["location_id"]))
    order_rows = []
    for n, r in _read(orders_path, ["order_id", "order_date", "item"]):
        try:
            date.fromisoformat(r["order_date"])
        except ValueError:
            raise InputError(f"{orders_path} line {n}: bad date '{r['order_date']}'") from None
        order_rows.append((r["order_id"], r["order_date"], r["item"]))
    return Data(layout, items, slot_rows, order_rows)


# ---------- checks ----------

def run_checks(data):
    findings = []
    slots = {}
    by_loc = defaultdict(list)
    for item, loc_id in data.slot_rows:
        if loc_id not in data.layout:
            findings.append(Finding("SLT007", "ERROR", f"item {item} is on location {loc_id}, which is not in the layout"))
            continue
        by_loc[loc_id].append(item)
        slots[item] = loc_id
    for loc_id, held in sorted(by_loc.items()):
        if len(held) > 1:
            findings.append(Finding("SLT002", "ERROR", f"location {loc_id} holds {len(held)} items: {', '.join(held)}"))
    for item, loc_id in sorted(slots.items()):
        zone, locked = data.items[item]
        if data.layout[loc_id].zone != zone:
            note = " (locked, not fixed)" if locked else " (the optimizer fixes it)"
            findings.append(Finding("SLT001", "WARNING",
                                    f"{zone} item {item} is on {data.layout[loc_id].zone} location {loc_id}{note}"))
    unknown = [r for r in data.order_rows if r[2] not in data.items]
    if unknown:
        ids = sorted({r[2] for r in unknown})
        findings.append(Finding("SLT003", "WARNING",
                                f"{len(unknown)} order line(s) with unknown item skipped: {', '.join(ids)}"))
    locked_locs = {slots[i] for i, (_, lk) in data.items.items() if lk and i in slots}
    for zone in ZONES:
        movable = sum(1 for z, lk in data.items.values() if z == zone and not lk)
        free = sum(1 for loc in data.layout.values() if loc.zone == zone and loc.loc_id not in locked_locs)
        if movable > free:
            findings.append(Finding("SLT004", "ERROR",
                                    f"zone {zone}: {movable} non-locked items but only {free} free locations"))
    for item, (_, locked) in sorted(data.items.items()):
        if item not in slots:
            if locked:
                findings.append(Finding("SLT005", "ERROR", f"locked item {item} has no current slot"))
            else:
                findings.append(Finding("SLT006", "WARNING", f"item {item} has no current slot (unslotted)"))
    findings.sort(key=lambda f: f.code)
    return CheckResult(findings, slots, len(unknown))


# ---------- orders and split ----------

def group_orders(order_rows, items):
    """Return {order_id: (date, [item, ...])}. Unknown items are removed (SLT003)."""
    orders = {}
    for order_id, day, item in order_rows:
        d, lines = orders.get(order_id, (day, []))
        if item in items:
            lines.append(item)
        orders[order_id] = (min(d, day), lines)
    return orders


def split_orders(orders, share):
    """Sort by (date, order_id); the first floor(share * count) orders are the train set."""
    if not 0 <= share <= 1:
        raise InputError("--train-share must be between 0 and 1")
    keys = sorted(orders, key=lambda k: (orders[k][0], k))
    n = math.floor(Decimal(str(share)) * len(keys))
    return keys[:n], keys[n:]
