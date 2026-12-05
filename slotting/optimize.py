"""Slot assignment: SLT010 turnover, SLT011 swap refinement, SLT012 budget mode."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from fractions import Fraction

from .core import ZONES, InputError, dock_key, point, route_distance


@dataclass
class Plan:
    slots: dict                                  # item -> loc_id
    moves: list                                  # rows for moves.csv
    passes: int = 0                              # SLT011 passes run
    skipped: list = field(default_factory=list)  # budget mode: fixes not done
    fixes: int = None                            # --fixes-outside-budget: required fixes done
    improvements: int = None                     # --fixes-outside-budget: improvement moves


class Engine:
    """Hold one assignment and score a move or swap by its train distance gain."""

    def __init__(self, layout, params, orders, slots, fit=None):
        self.layout = layout
        self.fit = fit if fit is not None and fit.active else None
        self.pitch = params.pitch
        self.orders = [tuple(sorted(set(o))) for o in orders]
        self.by_item = {}
        for k, order in enumerate(self.orders):
            for item in order:
                self.by_item.setdefault(item, set()).add(k)
        self.xy = {lid: point(loc, params) for lid, loc in layout.items()}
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
        """True if moving i to loc is a legal move or swap (same zone, no locked item, both items fit)."""
        cur = self.slot.get(i)
        if loc == cur or (self.fit and not self.fit.ok(i, loc)):
            return False
        j = self.occ.get(loc)
        if j is None:
            return True
        if items[j][1] or cur is None:
            return False
        return self.layout[cur].zone == items[j][0] and not (self.fit and not self.fit.ok(j, cur))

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


def replen_rank(f, reps, replen_cm, total_cm, n_orders):
    """Item weight for SLT010 with --replen-cm: f + replenishments * replen_cm / mean order distance."""
    rank = defaultdict(int)
    for i in set(f) | set(reps):
        extra = Fraction(reps.get(i, 0) * replen_cm * n_orders, total_cm) if total_cm else 0
        rank[i] = f[i] + extra
    return rank


def _fit_assign(fit, active, dead, locs):
    """Give each item the nearest (active) or farthest (dead) fitting location.

    A choice is kept only if the items not yet placed can still all be matched to a fitting location.
    """
    items = active + dead
    cand = {i: [loc for loc in locs if fit.ok(i, loc)] for i in items}
    owner = {}  # loc -> item: a full matching of the items

    def augment(i, seen):
        for loc in cand[i]:
            if loc not in seen:
                seen.add(loc)
                if loc not in owner or augment(owner[loc], seen):
                    owner[loc] = i
                    return True
        return False

    for i in items:
        if not augment(i, set()):
            raise InputError(f"SLT017: item {i} finds no fitting location")
    placed, out = set(), {}
    for i in items:
        for loc in (cand[i] if i in active else cand[i][::-1]):
            if loc in placed:
                continue
            k = owner.get(loc)
            if k != i:
                home = next(x for x, v in owner.items() if v == i)
                del owner[home]
                owner[loc] = i
                if k is not None and not augment(k, placed | {loc}):
                    owner[loc], owner[home] = k, i  # undo, try the next location
                    continue
            placed.add(loc)
            out[i] = loc
            break
        else:
            raise InputError(f"SLT017: item {i} finds no fitting location")
    return out


def turnover(layout, items, slots, f, params, fit=None, rank=None):
    """SLT010: assign the n-th item by turnover to the n-th nearest free location per zone.

    With fit rules, each item takes the nearest free location where it fits. `rank` replaces f for the order.
    """
    rank = f if rank is None else rank
    blocked = _locked_locs(items, slots)
    new = {i: slots[i] for i, (_, lk) in items.items() if lk and i in slots}
    for zone in ZONES:
        locs = _zone_locs(layout, zone, blocked, params)
        group = _by_turnover([i for i, (z, lk) in items.items() if z == zone and not lk], rank)
        if len(group) > len(locs):
            raise InputError(f"SLT004: zone {zone} has {len(group)} items for {len(locs)} locations")
        active = [i for i in group if f[i] > 0]
        dead = [i for i in group if f[i] == 0]
        if fit is not None and fit.active:
            new.update(_fit_assign(fit, active, dead, locs))
            continue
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


def budget(eng, items, f, params, max_moves, n_cand=20, n_near=60, fixes_outside=False, stats=None):
    """SLT012: steepest moves and swaps from the current layout with at most max_moves moved items.

    Unslotted items, zone mismatches and items that do not fit are placed first; they count against the budget.
    With fixes_outside, they do not count: max_moves then limits only the improvement moves.
    Return the items that could not be placed within the budget. `stats` receives fix details.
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
    fit = eng.fit
    fixes = [i for i, (z, lk) in items.items()
             if not lk and (i not in eng.slot or eng.layout[eng.slot[i]].zone != z
                            or (fit and not fit.ok(i, eng.slot[i])))]
    all_locs = {z: _zone_locs(eng.layout, z, set(), params) for z in ZONES}
    done = []
    for i in _by_turnover(fixes, f):
        free = next((loc for loc in all_locs[items[i][0]]
                     if loc not in eng.occ and (not fit or fit.ok(i, loc))), None)
        if free is None or (not fixes_outside and count_after(i, free) > max_moves):
            skipped.append(i)
            continue
        do(i, free)
        done.append(i)
    if fixes_outside:
        # From here the budget counts moves away from the fixed layout.
        orig.clear()
        orig.update(eng.slot)
        moved.clear()
        if stats is not None:
            stats["fixed"], stats["postfix"] = set(done), dict(eng.slot)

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
    if stats is not None:
        stats["fixes"], stats["improvements"] = len(done), len(moved)
    return skipped


def build_moves(orig, final, f, reason):
    """Rows for moves.csv: every item whose location changed."""
    return [(i, orig.get(i, ""), final[i], f[i], reason(i))
            for i in sorted(final) if final[i] != orig.get(i)]


def full_plan(layout, items, slots, train, params, fit=None, rank=None):
    f = train_lines(train)
    start = turnover(layout, items, slots, f, params, fit, rank)
    eng = Engine(layout, params, train, start, fit)
    passes = refine(eng, items, f if rank is None else rank, params)
    final = dict(eng.slot)
    moves = build_moves(slots, final, f, lambda i: "SWAP" if final[i] != start[i] else "TURNOVER")
    return Plan(final, moves, passes)


def budget_plan(layout, items, slots, train, params, max_moves, fit=None, fixes_outside=False):
    f = train_lines(train)
    eng = Engine(layout, params, train, slots, fit)
    stats = {}
    skipped = budget(eng, items, f, params, max_moves, fixes_outside=fixes_outside, stats=stats)
    final = dict(eng.slot)
    fixed, post = stats.get("fixed", ()), stats.get("postfix", {})
    moves = build_moves(slots, final, f, lambda i: "FIX" if i in fixed and final[i] == post[i] else "BUDGET")
    plan = Plan(final, moves, skipped=skipped)
    if fixes_outside:
        plan.fixes, plan.improvements = stats["fixes"], stats["improvements"]
    return plan
