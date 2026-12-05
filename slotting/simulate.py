"""Before and after route simulation on the train and holdout sets."""
import math
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal

from .core import order_distance

SIM_COLUMNS = ["set", "orders", "lines", "before_m", "after_m",
               "before_mean_order_m", "after_mean_order_m",
               "before_mean_line_m", "after_mean_line_m",
               "reduction_pct", "shorter", "equal", "longer"]


def meters(cm, n=1):
    """cm / 100 / n, 2 decimals, ROUND_HALF_UP. n = 0 gives 0.00."""
    if n == 0:
        return Decimal("0.00")
    return (Decimal(cm) / Decimal(100 * n)).quantize(Decimal("0.01"), ROUND_HALF_UP)


def reduction(before, after):
    """100 * (before - after) / before, 1 decimal, ROUND_HALF_UP."""
    if before == 0:
        return Decimal("0.0")
    return (Decimal(100 * (before - after)) / Decimal(before)).quantize(Decimal("0.1"), ROUND_HALF_UP)


def unit_totals(order_rows, qty, order_ids, items):
    """Return {item: units} over the orders in order_ids. A missing qty column counts 1 per line."""
    ids, units = set(order_ids), Counter()
    for k, (order_id, _, item) in enumerate(order_rows):
        if order_id in ids and item in items:
            units[item] += 1 if qty is None else qty[k]
    return units


def replenishments(units, attrs):
    """Return {item: ceil(units / slot_units)} for items that have slot_units."""
    return {i: math.ceil(n / attrs[i].slot_units) for i, n in units.items()
            if attrs.get(i) and attrs[i].slot_units}


def simulate_set(name, orders, before_slots, after_slots, layout, params):
    b = [order_distance(o, before_slots, layout, params) for o in orders]
    a = [order_distance(o, after_slots, layout, params) for o in orders]
    n, lines = len(orders), sum(len(o) for o in orders)
    tb, ta = sum(b), sum(a)
    return {
        "set": name, "orders": n, "lines": lines,
        "before_m": meters(tb), "after_m": meters(ta),
        "before_mean_order_m": meters(tb, n), "after_mean_order_m": meters(ta, n),
        "before_mean_line_m": meters(tb, lines), "after_mean_line_m": meters(ta, lines),
        "reduction_pct": reduction(tb, ta),
        "shorter": sum(1 for x, y in zip(b, a) if y < x),
        "equal": sum(1 for x, y in zip(b, a) if y == x),
        "longer": sum(1 for x, y in zip(b, a) if y > x),
        "before_cm": tb, "after_cm": ta,
    }


def table(rows):
    """Plain text table: orders, mean m per order before and after, reduction %."""
    out = [f"  {'set':<8}{'orders':>7}{'before m/order':>16}{'after m/order':>15}{'reduction %':>13}"]
    for r in rows:
        out.append(f"  {r['set']:<8}{r['orders']:>7}{r['before_mean_order_m']:>16}"
                   f"{r['after_mean_order_m']:>15}{r['reduction_pct']:>13}")
    return "\n".join(out)
