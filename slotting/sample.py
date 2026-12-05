"""Synthetic sample generator. Every random step uses random.Random(seed)."""
import csv
import json
import os
import random
from datetime import date, timedelta
from itertools import accumulate

AISLES, BAYS = 8, 20
N_ITEMS, N_ACTIVE, N_ORDERS = 120, 110, 2000
LINE_COUNTS, LINE_WEIGHTS = [1, 2, 3, 4, 5], [25, 30, 25, 12, 8]
# --v2: level -> (max cube cm3, max weight kg or None for no limit). Heavy items (18 and 24 kg) belong on levels 1-2.
V2_LEVELS = {1: (60000, 40), 2: (30000, 40), 3: (15000, None)}
V2_HEAVY_KG, V2_HEAVY_MAX_LEVEL = 15, 2


def _write(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)


def _make_pairs(rng):
    """8 affinity pairs among ranks 3..40; at most one item per pair is in the top 12."""
    while True:
        ranks = rng.sample(range(3, 41), 16)
        high = [r for r in ranks if r <= 12]
        if len(high) <= 8:
            break
    low = [r for r in ranks if r > 12]
    pairs = list(zip(high, low))
    rest = low[len(high):]
    pairs += list(zip(rest[0::2], rest[1::2]))
    return pairs


def generate(out_dir, seed=3, v2=False):
    """Write the sample. With v2, add three rack levels, cube, weight, quantity and slot_units.

    The v2 steps run after every v1 step, so the v1 part of the random stream does not change.
    """
    rng = random.Random(seed)
    os.makedirs(out_dir, exist_ok=True)
    locs = [(f"A{a:02d}-B{b:02d}", a, b, "COLD" if a == AISLES and b <= 10 else "AMB")
            for a in range(1, AISLES + 1) for b in range(1, BAYS + 1)]
    aisle_of = {lid: a for lid, a, _, _ in locs}
    ids = [f"DEMO-{3001 + k}" for k in range(N_ITEMS)]
    shuffled = ids[:]
    rng.shuffle(shuffled)
    active, dead = shuffled[:N_ACTIVE], shuffled[N_ACTIVE:]  # active[r - 1] has Zipf rank r
    mid = rng.randrange(41, 81)
    cold = [active[r - 1] for r in rng.sample([r for r in range(41, 111) if r != mid], 6)]
    locked = [active[0], active[1], active[mid - 1]]
    pairs = [(active[p - 1], active[q - 1]) for p, q in _make_pairs(rng)]

    slot, taken = {}, set()

    def free(pred):
        return [lid for lid, a, b, z in locs if lid not in taken and pred(a, b, z)]

    def put(item, lid):
        slot[item] = lid
        taken.add(lid)

    # Empty spots: 30 reserved in aisles 1-3, bays 6-20.
    empty_reserved = rng.sample(free(lambda a, b, z: a <= 3 and b >= 6), 30)
    taken.update(empty_reserved)
    # COLD items: 5 on COLD locations, 1 on an AMB location (SLT001).
    misplaced = rng.choice(cold)
    for item, lid in zip([c for c in cold if c != misplaced], rng.sample(free(lambda a, b, z: z == "COLD"), 5)):
        put(item, lid)
    put(misplaced, rng.choice(free(lambda a, b, z: z == "AMB" and 4 <= a <= 6)))
    # Dead items take the nearest spots.
    for item, lid in zip(dead, rng.sample(free(lambda a, b, z: a <= 2 and b <= 5), 10)):
        put(item, lid)
    # Locked items (rank 1, rank 2, one mid rank) in aisle 8.
    for item, lid in zip(locked, rng.sample(free(lambda a, b, z: a == 8 and b >= 11), 3)):
        put(item, lid)
    # The rest of the 12 highest-rank AMB items in aisle 7 and aisle 8 bays 11-20.
    top12 = active[:12]
    for item, lid in zip(top12[2:], rng.sample(free(lambda a, b, z: a == 7 or (a == 8 and b >= 11)), 10)):
        put(item, lid)
    # Affinity pairs sit in aisles at least 3 apart.
    for p, q in pairs:
        if q in slot:
            p, q = q, p
        if p not in slot:
            put(p, rng.choice(free(lambda a, b, z: z == "AMB" and a >= 6)))
        ap = aisle_of[slot[p]]
        put(q, rng.choice(free(lambda a, b, z: z == "AMB" and abs(a - ap) >= 3)))
    # All other AMB items on random free AMB locations.
    rest = [i for i in ids if i not in slot]
    for item, lid in zip(rest, rng.sample(free(lambda a, b, z: z == "AMB"), len(rest))):
        put(item, lid)

    # Orders: Zipf(1.0) over the active items plus affinity partners.
    partner = {}
    for p, q in pairs:
        partner[p], partner[q] = q, p
    cum = list(accumulate(1 / r for r in range(1, N_ACTIVE + 1)))
    start, days = date(2026, 1, 1), (date(2026, 2, 28) - date(2026, 1, 1)).days + 1
    orders = []
    for k in range(N_ORDERS):
        day = (start + timedelta(days=k * days // N_ORDERS)).isoformat()
        n = rng.choices(LINE_COUNTS, weights=LINE_WEIGHTS)[0]
        chosen, base = [], 0
        while base < n:
            item = rng.choices(active, cum_weights=cum)[0]
            if item in chosen:
                continue
            chosen.append(item)
            base += 1
            mate = partner.get(item)
            if mate and mate not in chosen and rng.random() < 0.4:
                chosen.append(mate)
        orders.append([f"O{k + 1:05d}", day, chosen])
    unknown = [f"DEMO-99{n:02d}" for n in range(1, 5)]
    for k, item in zip(rng.sample(range(N_ORDERS), 4), unknown):
        orders[k][2].append(item)

    item_rows = [(i, "COLD" if i in cold else "AMB", int(i in locked)) for i in ids]
    order_rows = [(oid, day, item) for oid, day, items in orders for item in items]
    layout_head, item_head, order_head = ["location_id", "aisle", "bay", "zone"], ["item", "zone", "locked"],         ["order_id", "order_date", "item"]
    v2_note = {}
    if v2:
        cube = {i: rng.choice([2000, 6000, 12000, 25000, 50000]) for i in ids}
        weight = {i: rng.choice([1, 3, 8, 14, 18, 24]) for i in ids}
        units = {i: rng.choice([10, 20, 40, 80]) for i in ids}
        # Each item takes a random level where it fits, so the current layout fits except the planted items.
        level = {i: rng.choice([lv for lv, (c, _) in V2_LEVELS.items()
                                if cube[i] <= c and not (weight[i] >= V2_HEAVY_KG and lv > V2_HEAVY_MAX_LEVEL)])
                 for i in sorted(slot)}
        heavy = sorted(i for i in slot if weight[i] >= V2_HEAVY_KG and i not in locked)
        unfit = sorted(rng.sample(heavy, 2))
        for i in unfit:
            level[i] = 3  # a heavy item on level 3 breaks the heavy rule (SLT016)
        slot = {i: f"{slot[i]}-L{level[i]}" for i in slot}
        base = locs
        locs = [(f"{lid}-L{lv}", a, b, z) for lid, a, b, z in base for lv in V2_LEVELS]
        layout_rows = [(f"{lid}-L{lv}", a, b, z, lv, V2_LEVELS[lv][0], V2_LEVELS[lv][1] or "")
                       for lid, a, b, z in base for lv in V2_LEVELS]
        layout_head += ["level", "max_cube_cm3", "max_weight_kg"]
        item_head += ["cube_cm3", "weight_kg", "slot_units"]
        item_rows = [r + (cube[r[0]], weight[r[0]], units[r[0]]) for r in item_rows]
        order_head.append("qty")
        order_rows = [r + (rng.choice([1, 1, 1, 2, 3, 5, 10]),) for r in order_rows]
        taken, empty_reserved = set(slot.values()), []
        v2_note = {"v2": {"levels": {str(k): {"max_cube_cm3": c, "max_weight_kg": w}
                                     for k, (c, w) in V2_LEVELS.items()},
                          "heavy_kg": V2_HEAVY_KG, "heavy_max_level": V2_HEAVY_MAX_LEVEL,
                          "heavy_items_on_level_3": unfit,
                          "note": "These items are heavy and sit on level 3 (SLT016). Run with "
                                  "--heavy-kg 15 --heavy-max-level 2 --level-cm 1:0,2:0,3:150."}}
    else:
        layout_rows = locs
    _write(os.path.join(out_dir, "layout.csv"), layout_head, layout_rows)
    _write(os.path.join(out_dir, "items.csv"), item_head, item_rows)
    _write(os.path.join(out_dir, "current_slots.csv"), ["item", "location_id"], sorted(slot.items()))
    _write(os.path.join(out_dir, "orders.csv"), order_head, order_rows)
    planted = {
        "seed": seed,
        "note": "Ranks are the Zipf ranks used to draw order lines (rank 1 is the most frequent).",
        "top12_amb": [{"rank": r, "item": active[r - 1], "location": slot[active[r - 1]]} for r in range(1, 13)],
        "locked": [{"rank": r, "item": active[r - 1], "location": slot[active[r - 1]]} for r in (1, 2, mid)],
        "affinity_pairs": [{"items": [p, q], "locations": [slot[p], slot[q]], "probability": 0.4} for p, q in pairs],
        "dead_items": sorted(dead),
        "cold_items": sorted(cold),
        "cold_item_on_amb": {"item": misplaced, "location": slot[misplaced]},
        "empty_locations": sorted(lid for lid, *_ in locs if lid not in taken or lid in empty_reserved),
        "unknown_order_items": unknown,
        "unknown_order_lines": 4,
        "expected": {"holdout_reduction_full_min_pct": 20.0,
                     "holdout_reduction_budget_min_pct": 10.0, "budget_max_moves": 30},
    }
    planted.update(v2_note)
    with open(os.path.join(out_dir, "planted.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(planted, fh, indent=2)
        fh.write("\n")
    return planted
