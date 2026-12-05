"""Data loading, geometry, the train/holdout split, and checks SLT001 to SLT007."""
import csv
import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

ZONES = ("AMB", "COLD")


class InputError(Exception):
    """Bad input or failed validation. The CLI exits with code 2."""


@dataclass(frozen=True)
class Params:
    pitch: int = 400
    bay: int = 120
    front: int = 300
    level_cm: dict = field(default_factory=dict)  # level -> extra walk-equivalent cm per pick
    heavy_kg: Decimal = None                      # items at or above this weight are heavy
    heavy_max_level: int = None                   # heavy items sit on this level or lower

    def penalty(self, level):
        return self.level_cm.get(level, 0)


@dataclass(frozen=True)
class Location:
    loc_id: str
    aisle: int
    bay: int
    zone: str
    level: int = 1
    max_cube: Decimal = None    # None means no limit
    max_weight: Decimal = None


@dataclass(frozen=True)
class ItemAttr:
    cube: Decimal = None        # None means unknown, the item fits any cube limit
    weight: Decimal = None
    slot_units: int = None      # units a pick face holds


@dataclass
class Data:
    layout: dict      # loc_id -> Location
    items: dict       # item -> (zone, locked)
    slot_rows: list   # [(item, loc_id)]
    order_rows: list  # [(order_id, order_date, item)]
    attrs: dict = field(default_factory=dict)  # item -> ItemAttr (optional items.csv columns)
    qty: list = None                           # qty per order row, or None without a qty column
    has_slot_units: bool = False               # items.csv has a slot_units column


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
    """Return the return-routing distance in cm for points given as (aisle, y[, level_penalty])."""
    deepest = {}
    extra = 0
    for aisle, y, *pen in points:
        if y > deepest.get(aisle, -1):
            deepest[aisle] = y
        extra += sum(pen)
    if not deepest:
        return 0
    return 2 * (max(deepest) - 1) * pitch + 2 * sum(deepest.values()) + 2 * extra


def point(loc, params):
    """Return the route point of a location: (aisle, y) plus the level penalty when it is not zero."""
    pen = params.penalty(loc.level)
    return (loc.aisle, coord(loc, params)[1]) + ((pen,) if pen else ())


def order_distance(items, slots, layout, params):
    """Return the route distance of one order. Items without a valid location are ignored."""
    points = []
    for item in set(items):
        loc = layout.get(slots.get(item))
        if loc:
            points.append(point(loc, params))
    return route_distance(points, params.pitch)


def dock_key(loc, params):
    """Sort key for 'nearest to the dock': (x + y + level penalty, aisle, bay, level)."""
    x, y = coord(loc, params)
    return (x + y + params.penalty(loc.level), loc.aisle, loc.bay, loc.level)


# ---------- loading ----------

def _read(path, cols, optional=()):
    """Return [(line, row)]. A row has the required columns and the optional ones the file has."""
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            missing = [c for c in cols if c not in (reader.fieldnames or [])]
            if missing:
                raise InputError(f"{path}: missing column(s): {', '.join(missing)}")
            use = list(cols) + [c for c in optional if c in (reader.fieldnames or [])]
            return [(n, {c: (row[c] or "").strip() for c in use}) for n, row in enumerate(reader, 2)]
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


def _opt_int(path, line, value, default=None):
    """Optional integer >= 1. A blank value gives the default."""
    return default if value == "" else _int(path, line, value)


def _opt_num(path, line, value):
    """Optional number > 0 as Decimal. A blank value gives None."""
    if value == "":
        return None
    try:
        n = Decimal(value)
        if not n.is_finite():
            raise InvalidOperation
    except InvalidOperation:
        raise InputError(f"{path} line {line}: '{value}' is not a number") from None
    if n <= 0:
        raise InputError(f"{path} line {line}: '{value}' must be more than 0")
    return n


def _zone(path, line, value):
    if value not in ZONES:
        raise InputError(f"{path} line {line}: zone '{value}' is not AMB or COLD")
    return value


def load(layout_path, items_path, slots_path, orders_path):
    layout = {}
    for n, r in _read(layout_path, ["location_id", "aisle", "bay", "zone"],
                      ["level", "max_cube_cm3", "max_weight_kg"]):
        if r["location_id"] in layout:
            raise InputError(f"{layout_path} line {n}: duplicate location {r['location_id']}")
        layout[r["location_id"]] = Location(
            r["location_id"], _int(layout_path, n, r["aisle"]), _int(layout_path, n, r["bay"]),
            _zone(layout_path, n, r["zone"]), _opt_int(layout_path, n, r.get("level", ""), 1),
            _opt_num(layout_path, n, r.get("max_cube_cm3", "")),
            _opt_num(layout_path, n, r.get("max_weight_kg", "")))
    items = {}
    attrs = {}
    has_units = False
    for n, r in _read(items_path, ["item", "zone", "locked"], ["cube_cm3", "weight_kg", "slot_units"]):
        has_units = has_units or "slot_units" in r
        if r["item"] in items:
            raise InputError(f"{items_path} line {n}: duplicate item {r['item']}")
        if r["locked"] not in ("0", "1"):
            raise InputError(f"{items_path} line {n}: locked must be 0 or 1")
        items[r["item"]] = (_zone(items_path, n, r["zone"]), r["locked"] == "1")
        attrs[r["item"]] = ItemAttr(_opt_num(items_path, n, r.get("cube_cm3", "")),
                                    _opt_num(items_path, n, r.get("weight_kg", "")),
                                    _opt_int(items_path, n, r.get("slot_units", "")))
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
    qty = []
    has_qty = False
    for n, r in _read(orders_path, ["order_id", "order_date", "item"], ["qty"]):
        has_qty = has_qty or "qty" in r
        try:
            date.fromisoformat(r["order_date"])
        except ValueError:
            raise InputError(f"{orders_path} line {n}: bad date '{r['order_date']}'") from None
        order_rows.append((r["order_id"], r["order_date"], r["item"]))
        qty.append(_opt_int(orders_path, n, r.get("qty", ""), 1))
    return Data(layout, items, slot_rows, order_rows, attrs, qty if has_qty else None, has_units)


def parse_level_cm(text):
    """Parse '1:0,2:0,3:150' into {level: cm}. Bad text is an input error."""
    out = {}
    try:
        for part in text.split(","):
            level, cm = part.split(":")
            level, cm = int(level), int(cm)
            if level < 1 or cm < 0 or level in out:
                raise ValueError
            out[level] = cm
    except ValueError:
        raise InputError(f"--level-cm '{text}': use LEVEL:CM pairs such as 1:0,2:0,3:150 "
                         "(level 1 or more, cm 0 or more, no repeated level)") from None
    return out


# ---------- fit ----------

class Fit:
    """Cube, weight and heavy-level rules. With no limit and no heavy rule, `active` is False."""

    def __init__(self, data, params):
        self.layout, self.attrs, self.params = data.layout, data.attrs, params
        self.active = params.heavy_kg is not None or any(
            loc.max_cube is not None or loc.max_weight is not None for loc in data.layout.values())

    def ok(self, item, loc_id):
        """True if the item fits the location. A blank limit or a blank item value never blocks."""
        loc, a = self.layout[loc_id], self.attrs.get(item)
        if a is None:
            return True
        if a.cube is not None and loc.max_cube is not None and a.cube > loc.max_cube:
            return False
        if a.weight is not None:
            if loc.max_weight is not None and a.weight > loc.max_weight:
                return False
            hk = self.params.heavy_kg
            if hk is not None and a.weight >= hk and loc.level > self.params.heavy_max_level:
                return False
        return True


def _greedy_fit(fit, items, locs):
    """SLT017 check: largest cube first, each item takes the tightest free fitting location.

    Return the first item that finds no location, or None.
    """
    inf = Decimal("Infinity")
    order = sorted(locs, key=lambda lid: (fit.layout[lid].max_cube or inf, fit.layout[lid].max_weight or inf, lid))
    free = list(order)
    none = ItemAttr()
    for item in sorted(items, key=lambda i: (-(fit.attrs.get(i, none).cube or 0),
                                             -(fit.attrs.get(i, none).weight or 0), i)):
        spot = next((lid for lid in free if fit.ok(item, lid)), None)
        if spot is None:
            return item
        free.remove(spot)
    return None


# ---------- checks ----------

def run_checks(data, fit=None):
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
    active = fit is not None and fit.active
    for zone in ZONES:
        movable = sum(1 for z, lk in data.items.values() if z == zone and not lk)
        movers = [i for i, (z, lk) in data.items.items() if z == zone and not lk]
        free_locs = [loc.loc_id for loc in data.layout.values() if loc.zone == zone and loc.loc_id not in locked_locs]
        # With fit rules, a free location counts only if some item of the zone fits it.
        free = sum(1 for lid in free_locs if any(fit.ok(i, lid) for i in movers)) if active else len(free_locs)
        if movable > free:
            findings.append(Finding("SLT004", "ERROR",
                                    f"zone {zone}: {movable} non-locked items but only {free} free locations"))
    for item, (_, locked) in sorted(data.items.items()):
        if item not in slots:
            if locked:
                findings.append(Finding("SLT005", "ERROR", f"locked item {item} has no current slot"))
            else:
                findings.append(Finding("SLT006", "WARNING", f"item {item} has no current slot (unslotted)"))
    if active:
        findings += _fit_findings(data, fit, slots, locked_locs)
    findings.sort(key=lambda f: f.code)
    return CheckResult(findings, slots, len(unknown))


def _fit_findings(data, fit, slots, locked_locs):
    """SLT015, SLT016 and SLT017."""
    out, nofit = [], set()
    zone_locs = {z: [l.loc_id for l in data.layout.values() if l.zone == z] for z in ZONES}
    for item, (zone, _) in sorted(data.items.items()):
        if not any(fit.ok(item, lid) for lid in zone_locs[zone]):
            nofit.add(item)
            out.append(Finding("SLT015", "ERROR", f"item {item} fits no {zone} location"))
    for item, loc_id in sorted(slots.items()):
        if not fit.ok(item, loc_id):
            note = " (locked, not fixed)" if data.items[item][1] else " (the optimizer fixes it)"
            out.append(Finding("SLT016", "WARNING", f"item {item} does not fit its current location {loc_id}{note}"))
    for zone in ZONES:
        movers = [i for i, (z, lk) in data.items.items() if z == zone and not lk and i not in nofit]
        free = [lid for lid in zone_locs[zone] if lid not in locked_locs]
        stuck = _greedy_fit(fit, movers, free)
        if stuck:
            out.append(Finding("SLT017", "ERROR",
                               f"zone {zone} cannot hold its items by fit: item {stuck} finds no free fitting location "
                               "in the largest-cube-first check"))
    return out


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
