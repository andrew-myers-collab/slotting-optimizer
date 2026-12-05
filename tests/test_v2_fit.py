import os
import tempfile
import unittest
from collections import Counter
from decimal import Decimal as D

from slotting.cli import optimize
from slotting.core import Data, Fit, ItemAttr, Location, Params, load, run_checks
from slotting.optimize import Engine, budget_plan, turnover
from tests.helpers2 import ITEMS_HEAD, LAYOUT_HEAD, ORDERS_HEAD, v2_sample, write_files

HEAVY = Params(heavy_kg=D(15), heavy_max_level=2)


def loc(lid, bay, level=1, cube=None, weight=None, zone="AMB"):
    return Location(lid, 1, bay, zone, level, cube and D(cube), weight and D(weight))


def make(locs, attrs, params=Params(), slots=(), locked=()):
    """Build Data and a Fit from Location objects and {item: ItemAttr}."""
    layout = {x.loc_id: x for x in locs}
    items = {i: ("AMB", i in locked) for i in attrs}
    return Data(layout, items, list(slots), [], attrs), Fit(Data(layout, items, [], [], attrs), params)


def attr(cube=None, weight=None):
    return ItemAttr(cube and D(cube), weight and D(weight))


class FitRuleTest(unittest.TestCase):
    def test_fit_rule(self):
        _, fit = make([loc("S", 1, cube=100, weight=10), loc("U", 2), loc("H3", 3, level=3)],
                      {"ok": attr(100, 10), "big": attr(101), "heavy": attr(weight=11), "none": attr(),
                       "h": attr(weight=15), "light": attr(weight="14.9")}, HEAVY)
        self.assertTrue(fit.ok("ok", "S"))           # equal to the limit fits
        self.assertFalse(fit.ok("big", "S"))         # cube above the limit
        self.assertFalse(fit.ok("heavy", "S"))       # weight above the limit
        self.assertTrue(fit.ok("big", "U"))          # a blank limit means no limit
        self.assertTrue(fit.ok("none", "S"))         # a blank item value never blocks
        self.assertFalse(fit.ok("h", "H3"))          # 15 kg is heavy and level 3 is above 2
        self.assertTrue(fit.ok("light", "H3"))
        self.assertTrue(fit.ok("h", "U"))

    def test_slt015_item_fits_no_location(self):
        data, fit = make([loc("S", 1, cube=100), loc("T", 2, cube=50)], {"a": attr(60), "b": attr(500)},
                         slots=[("a", "S")])
        res = run_checks(data, fit)
        found = [f for f in res.findings if f.code == "SLT015"]
        self.assertEqual([f.level for f in found], ["ERROR"])
        self.assertIn("item b", found[0].message)

    def test_slt016_found_and_fixed_by_the_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = write_files(
                tmp, (LAYOUT_HEAD + ["max_cube_cm3"], [("A01-B01", 1, 1, "AMB", 100), ("A01-B02", 1, 2, "AMB", 100),
                                                       ("A01-B03", 1, 3, "AMB", 10)]),
                (ITEMS_HEAD + ["cube_cm3"], [("a", "AMB", 0, 50), ("b", "AMB", 0, 5)]),
                [("a", "A01-B03"), ("b", "A01-B01")],
                (ORDERS_HEAD, [("O1", "2026-01-01", "a"), ("O2", "2026-01-02", "b")]))
            run = optimize(*paths, os.path.join(tmp, "out"), max_moves=1)
            self.assertEqual([f.code for f in run["checks"].findings], ["SLT016"])
            self.assertIn("the optimizer fixes it", str(run["checks"].findings[0]))
            self.assertEqual(run["plan"].slots["a"], "A01-B02")  # nearest free location where a fits
            # A locked item stays and the finding says so.
            data = load(*paths)
            locked = {i: (z, True) if i == "a" else (z, lk) for i, (z, lk) in data.items.items()}
            data.items.update(locked)
            res = run_checks(data, Fit(data, Params()))
            self.assertIn("locked, not fixed", str(res.findings[0]))

    def test_swap_refused_when_it_breaks_fit(self):
        locs = [loc("L1", 1, cube=100), loc("L2", 2, cube=10)]
        attrs = {"a": attr(100), "b": attr(5)}
        slots = {"a": "L1", "b": "L2"}
        items = {"a": ("AMB", False), "b": ("AMB", False)}
        layout = {x.loc_id: x for x in locs}
        _, fit = make(locs, attrs)
        free = Engine(layout, Params(), [["b"]], slots)
        self.assertTrue(free.allowed(items, "b", "L1"))           # no fit rule: the swap is legal
        tight = Engine(layout, Params(), [["b"]], slots, fit)
        self.assertFalse(tight.allowed(items, "b", "L1"))         # a would not fit L2
        self.assertFalse(tight.allowed(items, "a", "L1"))         # same location

    def test_heavy_item_stays_low(self):
        # Without the rule the top item takes A01-B01-L3, the nearest. With it, the heavy item takes level 1.
        locs = [loc("N3", 1, level=3), loc("F1", 2, level=1)]
        attrs = {"h": attr(weight=20), "l": attr(weight=1)}
        items = {"h": ("AMB", False), "l": ("AMB", False)}
        data, fit = make(locs, attrs, HEAVY)
        f = Counter(h=9, l=1)
        layout = data.layout
        self.assertEqual(turnover(layout, items, {}, f, HEAVY)["h"], "N3")
        new = turnover(layout, items, {}, f, HEAVY, fit)
        self.assertEqual((new["h"], new["l"]), ("F1", "N3"))

    def test_slt017_zone_cannot_hold_items_by_fit(self):
        # Two items fit only the big location, so no placement exists. Each item alone fits one location.
        data, fit = make([loc("BIG", 1, cube=100), loc("SMALL", 2, cube=10)], {"x": attr(100), "y": attr(100)})
        res = run_checks(data, fit)
        codes = [f.code for f in res.errors]
        self.assertIn("SLT017", codes)
        self.assertNotIn("SLT015", codes)
        # A zone that can hold its items by fit gives no SLT017.
        data, fit = make([loc("BIG", 1, cube=100), loc("SMALL", 2, cube=10)], {"x": attr(100), "y": attr(5)})
        self.assertEqual(run_checks(data, fit).errors, [])

    def test_no_columns_unchanged(self):
        data, fit = make([loc("A", 1), loc("B", 2)], {"x": attr(), "y": attr()})
        self.assertFalse(fit.active)
        self.assertEqual(run_checks(data, fit).findings, run_checks(data).findings)
        with tempfile.TemporaryDirectory() as tmp:
            a, b = os.path.join(tmp, "a"), os.path.join(tmp, "b")
            os.makedirs(a)
            os.makedirs(b)
            rows = [("A01-B01", 1, 1, "AMB"), ("A01-B02", 1, 2, "AMB"), ("A01-B03", 1, 3, "AMB")]
            kw = dict(slots=[("x", "A01-B03"), ("y", "A01-B02")],
                      orders=(ORDERS_HEAD, [("O1", "2026-01-01", "x"), ("O2", "2026-01-02", "x")]))
            plain = write_files(a, (LAYOUT_HEAD, rows), (ITEMS_HEAD, [("x", "AMB", 0), ("y", "AMB", 0)]), **kw)
            blank = write_files(b, (LAYOUT_HEAD + ["max_cube_cm3", "max_weight_kg"], [r + ("", "") for r in rows]),
                                (ITEMS_HEAD + ["cube_cm3", "weight_kg"], [("x", "AMB", 0, 5, 2), ("y", "AMB", 0, "", "")]),
                                **kw)
            one = optimize(*plain, os.path.join(a, "out"), share=1.0)
            two = optimize(*blank, os.path.join(b, "out"), share=1.0)
            self.assertEqual(one["plan"].slots, two["plan"].slots)
            self.assertEqual(one["plan"].moves, two["plan"].moves)


class FitSampleTest(unittest.TestCase):
    """Every assignment, move and swap fits on the v2 sample."""

    @classmethod
    def setUpClass(cls):
        cls.tmp, cls.paths = v2_sample()
        cls.data = load(*cls.paths)
        cls.fit = Fit(cls.data, HEAVY)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_sample_has_two_unfit_items(self):
        codes = Counter(f.code for f in run_checks(self.data, self.fit).findings)
        self.assertEqual(codes["SLT016"], 2)
        self.assertEqual(sum(1 for i, lid in run_checks(self.data, self.fit).slots.items()
                             if not self.fit.ok(i, lid)), 2)

    def test_full_and_budget_plans_fit(self):
        for kw in ({}, {"max_moves": 10}):
            run = optimize(*self.paths, os.path.join(self.tmp.name, "out"), params=HEAVY, **kw)
            bad = [i for i, lid in run["plan"].slots.items() if not self.fit.ok(i, lid)]
            self.assertEqual(bad, [], kw)

    def test_budget_plan_keeps_locked_items(self):
        res = run_checks(self.data, self.fit)
        plan = budget_plan(self.data.layout, self.data.items, res.slots, [["DEMO-3003", "DEMO-3004"]] * 5, HEAVY,
                           10, self.fit)
        for i, (_, locked) in self.data.items.items():
            if locked:
                self.assertEqual(plan.slots[i], res.slots[i])


if __name__ == "__main__":
    unittest.main()
