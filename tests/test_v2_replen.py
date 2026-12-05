import contextlib
import csv
import io
import os
import tempfile
import unittest
from collections import Counter
from fractions import Fraction

from slotting.cli import main, optimize
from slotting.core import InputError, ItemAttr, Params, load, order_distance
from slotting.optimize import replen_rank, turnover, train_lines
from slotting.simulate import SIM_COLUMNS, replenishments, unit_totals
from tests.helpers import grid
from tests.helpers2 import ITEMS_HEAD, LAYOUT_HEAD, ORDERS_HEAD, write_files

LAYOUT = (LAYOUT_HEAD, [("A01-B01", 1, 1, "AMB"), ("A01-B02", 1, 2, "AMB")])
SLOTS = [("a", "A01-B01"), ("b", "A01-B02")]


def sim_rows(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


class ReplenTest(unittest.TestCase):
    def test_units_sum(self):
        rows = [("O1", "d", "a"), ("O1", "d", "a"), ("O2", "d", "b"), ("O3", "d", "zz")]
        units = unit_totals(rows, [2, 3, 4, 9], ["O1", "O2", "O3"], {"a": 1, "b": 1})
        self.assertEqual(units, Counter(a=5, b=4))             # unknown item skipped, duplicate lines add up
        self.assertEqual(unit_totals(rows, [2, 3, 4, 9], ["O2"], {"a": 1, "b": 1}), Counter(b=4))
        self.assertEqual(unit_totals(rows, None, ["O1"], {"a": 1}), Counter(a=2))  # no qty column: 1 per line

    def test_blank_qty_is_one_and_bad_qty_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = write_files(tmp, LAYOUT, (ITEMS_HEAD, [("a", "AMB", 0)]), [],
                                (ORDERS_HEAD + ["qty"], [("O1", "2026-01-01", "a", ""), ("O2", "2026-01-01", "a", 4)]))
            self.assertEqual(load(*paths).qty, [1, 4])
            paths = write_files(tmp, LAYOUT, (ITEMS_HEAD, [("a", "AMB", 0)]), [],
                                (ORDERS_HEAD + ["qty"], [("O1", "2026-01-01", "a", "0")]))
            with self.assertRaises(InputError) as cm:
                load(*paths)
            self.assertIn("orders.csv line 2", str(cm.exception))

    def test_ceil_rule(self):
        attrs = {"a": ItemAttr(slot_units=2), "b": ItemAttr(slot_units=4), "c": ItemAttr(), "d": ItemAttr(slot_units=5)}
        reps = replenishments(Counter(a=5, b=4, c=9, d=5), attrs)
        self.assertEqual(reps, {"a": 3, "b": 1, "d": 1})        # ceil(5/2), ceil(4/4), ceil(5/5); c has no slot_units

    def test_no_column_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = write_files(tmp, LAYOUT, (ITEMS_HEAD, [("a", "AMB", 0), ("b", "AMB", 0)]), SLOTS,
                                (ORDERS_HEAD, [("O1", "2026-01-01", "a")]))
            run = optimize(*paths, os.path.join(tmp, "out"), share=1.0)
            with open(run["paths"]["simulation.csv"], encoding="utf-8") as fh:
                self.assertEqual(fh.readline().strip().split(","), SIM_COLUMNS)
            self.assertNotIn("Replenishments", run["text"])

    def test_report_columns_appear(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = write_files(
                tmp, LAYOUT, (ITEMS_HEAD + ["slot_units"], [("a", "AMB", 0, 4), ("b", "AMB", 0, "")]), SLOTS,
                (ORDERS_HEAD + ["qty"], [("O1", "2026-01-01", "a", 3), ("O2", "2026-01-02", "a", 3),
                                         ("O3", "2026-01-03", "b", 5), ("O4", "2026-01-04", "a", 2)]))
            run = optimize(*paths, os.path.join(tmp, "out"), share=0.75)
            train, hold = sim_rows(run["paths"]["simulation.csv"])
            self.assertEqual(list(train)[-2:], ["units", "replenishments"])
            # Train: O1..O3 -> a 6 units, b 5 units. a needs ceil(6/4) = 2; b has no slot_units.
            self.assertEqual((train["units"], train["replenishments"]), ("11", "2"))
            self.assertEqual((hold["units"], hold["replenishments"]), ("2", "1"))
            self.assertIn("Replenishments (train, holdout; the plan does not change them): 2, 1", run["text"])

    def test_replen_cm_changes_item_order_as_computed(self):
        # a: 3 single-line orders, 1 unit each, slot_units 100. b: 2 orders, 10 units each, slot_units 2.
        _, layout = grid(1, 2)
        slots = {"a": "A01-B01", "b": "A01-B02"}
        orders = [["a"]] * 3 + [["b"]] * 2
        total = sum(order_distance(o, slots, layout, Params()) for o in orders)
        self.assertEqual(total, 3 * 600 + 2 * 840)
        f = train_lines(orders)
        reps = replenishments(Counter(a=3, b=20), {"a": ItemAttr(slot_units=100), "b": ItemAttr(slot_units=2)})
        self.assertEqual(reps, {"a": 1, "b": 10})
        rank = replen_rank(f, reps, 2000, total, len(orders))
        # weight = f + replenishments * replen_cm / mean order distance, mean = 3480 / 5
        self.assertEqual(rank["a"], 3 + Fraction(1 * 2000 * 5, 3480))
        self.assertEqual(rank["b"], 2 + Fraction(10 * 2000 * 5, 3480))
        items = {"a": ("AMB", False), "b": ("AMB", False)}
        plain = turnover(layout, items, {}, f, Params())
        weighted = turnover(layout, items, {}, f, Params(), rank=rank)
        self.assertEqual((plain["a"], plain["b"]), ("A01-B01", "A01-B02"))
        self.assertEqual((weighted["b"], weighted["a"]), ("A01-B01", "A01-B02"))

    def test_replen_cm_needs_slot_units_and_full_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = write_files(tmp, LAYOUT, (ITEMS_HEAD, [("a", "AMB", 0)]), [("a", "A01-B01")],
                                (ORDERS_HEAD, [("O1", "2026-01-01", "a")]))
            with self.assertRaises(InputError):
                optimize(*paths, os.path.join(tmp, "out"), replen_cm=2000)
            with contextlib.redirect_stderr(io.StringIO()):
                code = main(["optimize", "--layout", paths[0], "--items", paths[1], "--slots", paths[2],
                             "--orders", paths[3], "--out", os.path.join(tmp, "o"), "--replen-cm", "5",
                             "--max-moves", "3"])
            self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
