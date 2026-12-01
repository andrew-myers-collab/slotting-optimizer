"""Slot assignment: SLT010 turnover, SLT011 swap refinement, SLT012 budget mode."""
from collections import Counter
from dataclasses import dataclass, field

from .core import ZONES, InputError, coord, dock_key, route_distance


@dataclass
class Plan:
    slots: dict                                  # item -> loc_id
    moves: list                                  # rows for moves.csv
    passes: int = 0                              # SLT011 passes run
    skipped: list = field(default_factory=list)  # budget mode: fixes not done


class Engine:
    """Hold one assignment and score a move or swap by its train distance gain."""

    def __init__(self, layout, params, orders, slots):
        self.layout = layout
        self.pitch = params.pitch
        self.orders = [tuple(sorted(set(o))) for o in orders]
        self.by_item = {}
        for k, order in enumerate(self.orders):
            for item in order:
                self.by_item.setdefault(item, set()).add(k)
        self.xy = {lid: (loc.aisle, coord(loc, params)[1]) for lid, loc in layout.items()}
        self.slot = dict(slots)
        self.occ = {lid: i for i, lid in self.slot.items()}
        self.pos = {i: self.xy[lid] for i, lid in self.slot.items()}
        self.dist = [self._dist(o) for o in self.orders]

    def _dist(self, order):
        pos = self.pos
        return route_distance([pos[i] for i in order if i in pos], self.pitch)

    def _affected(self, i, j):
        ks = self.by_item.get(i, set())
        return ks | self.by_item.get(j, set()) if j else ks

    def total(self):
        return sum(self.dist)

    def allowed(self, items, i, loc):
        """True if moving i to loc is a legal move or swap (same zone, no locked item)."""
        cur = self.slot.get(i)
        if loc == cur:
            return False
        j = self.occ.get(loc)
        if j is None:
            return True
        if items[j][1] or cur is None:
            return False
        return self.layout[cur].zone == items[j][0]

    def gain(self, i, loc):
        """Return (distance before - after) over train orders that contain i or the occupant of loc."""
        j = self.occ.get(loc)
        ks = self._affected(i, j)
        if not ks:
            return 0
        before = sum(self.dist[k] for k in ks)
        old_i = self.pos.get(i)
        self.pos[i] = self.xy[loc]
        if j:
            old_j = self.pos[j]
            self.pos[j] = old_i
        after = sum(self._dist(self.orders[k]) for k in ks)
        if old_i is None:
            del self.pos[i]
        else:
            self.pos[i] = old_i
        if j:
            self.pos[j] = old_j
        return before - after

    def apply(self, i, loc):
        """Move i to loc; swap with the occupant if there is one. Return the occupant."""
        j = self.occ.get(loc)
        old = self.slot.get(i)
        if old is not None:
            del self.occ[old]
        self.slot[i], self.occ[loc], self.pos[i] = loc, i, self.xy[loc]
        if j:
            self.slot[j], self.occ[old], self.pos[j] = old, j, self.xy[old]
        for k in self._affected(i, j):
            self.dist[k] = self._dist(self.orders[k])
        return j


def train_lines(orders):
    """f_i: number of train lines per item."""
    return Counter(item for order in orders for item in order)


def _by_turnover(items, f):
    return sorted(items, key=lambda i: (-f[i], i))


def _locked_locs(items, slots):
    return {slots[i] for i, (_, lk) in items.items() if lk and i in slots}


def _zone_locs(layout, zone, blocked, params):
    locs = [loc for loc in layout.values() if loc.zone == zone and loc.loc_id not in blocked]
    return [loc.loc_id for loc in sorted(locs, key=lambda loc: dock_key(loc, params))]


def turnover(layout, items, slots, f, params):
    """SLT010: assign the n-th item by turnover to the n-th nearest free location per zone."""
    blocked = _locked_locs(items, slots)
    new = {i: slots[i] for i, (_, lk) in items.items() if lk and i in slots}
    for zone in ZONES:
        locs = _zone_locs(layout, zone, blocked, params)
        group = _by_turnover([i for i, (z, lk) in items.items() if z == zone and not lk], f)
        if len(group) > len(locs):
            raise InputError(f"SLT004: zone {zone} has {len(group)} items for {len(locs)} locations")
        active = [i for i in group if f[i] > 0]
        dead = [i for i in group if f[i] == 0]
        new.update(zip(active, locs))
        # Items with no train lines take the farthest locations.
        new.update(zip(dead, locs[len(locs) - len(dead):]))
    return new


def refine(eng, items, f, params, max_passes=5, n_cand=30, n_near=60):
    """SLT011: apply the best move or swap per candidate; stop after a pass with no change. Return passes."""
    blocked = _locked_locs(items, eng.slot)
    near = {z: _zone_locs(eng.layout, z, blocked, params)[:n_near] for z in ZONES}
    cands = _by_turnover([i for i, (_, lk) in items.items() if not lk and i in eng.slot], f)[:n_cand]
    passes = 0
    while passes < max_passes:
        passes += 1
        applied = 0
        for i in cands:
            best = None
            for loc in near[items[i][0]]:
                if not eng.allowed(items, i, loc):
                    continue
                g = eng.gain(i, loc)
                if g >= 1 and (best is None or (-g, loc) < (-best[0], best[1])):
                    best = (g, loc)
            if best:
                eng.apply(i, best[1])
                applied += 1
        if not applied:
            break
    return passes


def budget(eng, items, f, params, max_moves, n_cand=20, n_near=60):
    """SLT012: steepest moves and swaps from the current layout with at most max_moves moved items.

    Unslotted items and zone mismatches are placed first; they count against the budget.
    Return the items that could not be placed within the budget.
    """
    if max_moves < 0:
        raise InputError("--max-moves must be 0 or more")
    orig = dict(eng.slot)
    moved = set()

    def count_after(i, loc):
        j, old = eng.occ.get(loc), eng.slot.get(i)
        n = len(moved)
        for item, new in ((i, loc), (j, old)) if j else ((i, loc),):
            n += (new != orig.get(item)) - (item in moved)
        return n

    def do(i, loc):
        j = eng.apply(i, loc)
        for item in (i, j) if j else (i,):
            (moved.add if eng.slot.get(item) != orig.get(item) else moved.discard)(item)

    skipped = []
    fixes = [i for i, (z, lk) in items.items()
             if not lk and (i not in eng.slot or eng.layout[eng.slot[i]].zone != z)]
    all_locs = {z: _zone_locs(eng.layout, z, set(), params) for z in ZONES}
    for i in _by_turnover(fixes, f):
        free = next((loc for loc in all_locs[items[i][0]] if loc not in eng.occ), None)
        if free is None or count_after(i, free) > max_moves:
            skipped.append(i)
            continue
        do(i, free)

    blocked = _locked_locs(items, eng.slot)
    near = {z: _zone_locs(eng.layout, z, blocked, params)[:n_near] for z in ZONES}
    cands = _by_turnover([i for i, (_, lk) in items.items() if not lk], f)[:n_cand]
    for _ in range(max_moves):
        best = None
        for i in cands:
            for loc in near[items[i][0]]:
                if not eng.allowed(items, i, loc) or count_after(i, loc) > max_moves:
                    continue
                g = eng.gain(i, loc)
                if g >= 1 and (best is None or (-g, i, loc) < best):
                    best = (-g, i, loc)
        if best is None:
            break
        do(best[1], best[2])
    return skipped


def build_moves(orig, final, f, reason):
    """Rows for moves.csv: every item whose location changed."""
    return [(i, orig.get(i, ""), final[i], f[i], reason(i))
            for i in sorted(final) if final[i] != orig.get(i)]


def full_plan(layout, items, slots, train, params):
    f = train_lines(train)
    start = turnover(layout, items, slots, f, params)
    eng = Engine(layout, params, train, start)
    passes = refine(eng, items, f, params)
    final = dict(eng.slot)
    moves = build_moves(slots, final, f, lambda i: "SWAP" if final[i] != start[i] else "TURNOVER")
    return Plan(final, moves, passes)


def budget_plan(layout, items, slots, train, params, max_moves):
    f = train_lines(train)
    eng = Engine(layout, params, train, slots)
    skipped = budget(eng, items, f, params, max_moves)
    final = dict(eng.slot)
    return Plan(final, build_moves(slots, final, f, lambda i: "BUDGET"), skipped=skipped)
