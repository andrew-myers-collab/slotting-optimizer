import unittest
from collections import Counter

from slotting.core import Location, Params
from slotting.optimize import Engine, budget, budget_plan, refine, train_lines, turnover
from tests.helpers import grid

P = Params()


class TurnoverTest(unittest.TestCase):
    def setUp(self):
        _, self.layout = grid(1, 5)

    def test_ranking_order(self):
        items = {"a": ("AMB", False), "b": ("AMB", False), "c": ("AMB", False)}
        new = turnover(self.layout, items, {}, Counter(a=1, b=3, c=2), P)
        self.assertEqual((new["b"], new["c"], new["a"]), ("A01-B01", "A01-B02", "A01-B03"))

    def test_ties_by_item_id(self):
        items = {"b": ("AMB", False), "a": ("AMB", False)}
        new = turnover(self.layout, items, {}, Counter(a=2, b=2), P)
        self.assertEqual((new["a"], new["b"]), ("A01-B01", "A01-B02"))

    def test_dead_items_take_farthest(self):
        items = {"a": ("AMB", False), "d": ("AMB", False)}
        new = turnover(self.layout, items, {}, Counter(a=2), P)
        self.assertEqual((new["a"], new["d"]), ("A01-B01", "A01-B05"))

    def test_zone_separation(self):
        layout = dict(self.layout)
        layout["A02-B01"] = Location("A02-B01", 2, 1, "COLD")
        items = {"a": ("AMB", False), "c": ("COLD", False)}
        new = turnover(layout, items, {}, Counter(c=9, a=1), P)
        self.assertEqual((new["c"], new["a"]), ("A02-B01", "A01-B01"))

    def test_locked_excluded(self):
        items = {"k": ("AMB", True), "a": ("AMB", False)}
        new = turnover(self.layout, items, {"k": "A01-B01"}, Counter(a=5, k=1), P)
        self.assertEqual((new["k"], new["a"]), ("A01-B01", "A01-B02"))


class RefineTest(unittest.TestCase):
    """Hand-built 4-item case on a 2 x 2 grid.

    A01-B01 (0,300)  A01-B02 (0,420)  A02-B01 (400,300)  A02-B02 (400,420)
    x has 3 single-line orders at A01-B01 (600 each). w has 2 at A02-B02 (1640 each).
    Best test for w: swap with y on A01-B02, w orders become 840 each: gain 2 * 800 = 1600 cm.
    """

    def setUp(self):
        _, self.layout = grid(2, 2)
        self.items = {i: ("AMB", False) for i in "wxyz"}
        self.orders = [["x"]] * 3 + [["w"]] * 2
        self.slots = {"x": "A01-B01", "y": "A01-B02", "z": "A02-B01", "w": "A02-B02"}

    def test_one_swap_saves_known_cm(self):
        eng = Engine(self.layout, P, self.orders, self.slots)
        self.assertEqual(eng.total(), 3 * 600 + 2 * 1640)
        passes = refine(eng, self.items, train_lines(self.orders), P)
        self.assertEqual(eng.total(), 3 * 600 + 2 * 840)
        self.assertEqual((eng.slot["w"], eng.slot["y"]), ("A01-B02", "A02-B02"))
        self.assertEqual(passes, 2)

    def test_stops_at_five_passes(self):
        class AlwaysGain(Engine):
            def gain(self, i, loc):
                return 10
        eng = AlwaysGain(self.layout, P, self.orders, self.slots)
        self.assertEqual(refine(eng, self.items, train_lines(self.orders), P), 5)

    def test_gain_below_one_cm_not_applied(self):
        # Only y and z have no orders: every swap between them has gain 0.
        slots = {"x": "A01-B01", "w": "A01-B02", "y": "A02-B01", "z": "A02-B02"}
        eng = Engine(self.layout, P, [["x"], ["x"], ["w"]], slots)
        refine(eng, self.items, Counter(x=2, w=1), P)
        self.assertEqual(eng.slot, slots)

    def test_locked_item_never_swapped(self):
        items = dict(self.items, y=("AMB", True))
        eng = Engine(self.layout, P, self.orders, self.slots)
        refine(eng, items, train_lines(self.orders), P)
        self.assertEqual(eng.slot["y"], "A01-B02")


class BudgetTest(unittest.TestCase):
    """x (3 lines) on A02-B02 and w (2 lines) on A02-B01; A01-B01 and A01-B02 are free."""

    def setUp(self):
        _, self.layout = grid(2, 2)
        self.items = {"x": ("AMB", False), "w": ("AMB", False)}
        self.orders = [["x"]] * 3 + [["w"]] * 2
        self.slots = {"x": "A02-B02", "w": "A02-B01"}

    def plan(self, m):
        return budget_plan(self.layout, self.items, self.slots, self.orders, P, m)

    def test_zero_budget_gives_no_moves(self):
        plan = self.plan(0)
        self.assertEqual(plan.moves, [])
        self.assertEqual(plan.slots, self.slots)

    def test_steepest_choice(self):
        # x to A01-B01 saves 3 * 1040 = 3120 cm, the largest single gain.
        plan = self.plan(1)
        self.assertEqual(plan.moves, [("x", "A02-B02", "A01-B01", 3, "BUDGET")])

    def test_moves_never_exceed_budget(self):
        for m in range(4):
            self.assertLessEqual(len(self.plan(m).moves), m)

    def test_unslotted_fix_counts_against_budget(self):
        items = dict(self.items, u=("AMB", False))
        eng = Engine(self.layout, P, self.orders, self.slots)
        skipped = budget(eng, items, train_lines(self.orders), P, 0)
        self.assertEqual(skipped, ["u"])


if __name__ == "__main__":
    unittest.main()
