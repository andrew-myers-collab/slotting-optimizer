import contextlib
import io
import os
import tempfile
import unittest
from collections import Counter
from decimal import Decimal

from slotting.cli import main, optimize
from slotting.core import InputError, Location, Params, load, order_distance, parse_level_cm
from slotting.optimize import turnover
from slotting import sample
from tests.helpers2 import SAMPLE_DIR, ITEMS_HEAD, LAYOUT_HEAD, ORDERS_HEAD, v2_sample, write_files

LEVELS = Params(level_cm={2: 150})


def bay(level, b=1):
    return Location(f"A01-B{b:02d}-L{level}", 1, b, "AMB", level)


class LevelDistanceTest(unittest.TestCase):
    def setUp(self):
        self.layout = {loc.loc_id: loc for loc in (bay(1, 1), bay(2, 2))}
        self.slots = {"a": "A01-B01-L1", "b": "A01-B02-L2"}

    def test_penalty_added_per_pick(self):
        # Route: deepest y is 420, so 2 * 420 = 840. One pick on level 2: 2 * 150 = 300.
        self.assertEqual(order_distance(["a", "b"], self.slots, self.layout, LEVELS), 840 + 300)
        self.assertEqual(order_distance(["a", "b"], self.slots, self.layout, Params()), 840)

    def test_duplicate_item_counts_once(self):
        self.assertEqual(order_distance(["b", "b"], self.slots, self.layout, LEVELS), 840 + 300)

    def test_no_column_equals_today(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = dict(layout=(LAYOUT_HEAD, [("A01-B01", 1, 1, "AMB"), ("A01-B02", 1, 2, "AMB")]),
                        items=(ITEMS_HEAD, [("a", "AMB", 0), ("b", "AMB", 0)]),
                        slots=[("a", "A01-B02"), ("b", "A01-B01")],
                        orders=(ORDERS_HEAD, [("O1", "2026-01-01", "a"), ("O2", "2026-01-02", "a"),
                                              ("O3", "2026-01-03", "b")]))
            plain = write_files(self._dir(tmp, "plain"), **args)
            args["layout"] = (LAYOUT_HEAD + ["level"], [r + ("",) for r in args["layout"][1]])
            blank = write_files(self._dir(tmp, "blank"), **args)
            self.assertTrue(all(loc.level == 1 for loc in load(*plain).layout.values()))
            a = optimize(*plain, os.path.join(tmp, "out_a"), share=1.0)
            b = optimize(*blank, os.path.join(tmp, "out_b"), share=1.0)
            self.assertEqual(a["plan"].slots, b["plan"].slots)
            self.assertEqual(a["plan"].slots["a"], "A01-B01")
            self.assertEqual([r["after_cm"] for r in a["sim"]], [r["after_cm"] for r in b["sim"]])

    @staticmethod
    def _dir(tmp, name):
        path = os.path.join(tmp, name)
        os.makedirs(path)
        return path


class LevelPlanTest(unittest.TestCase):
    def test_turnover_puts_top_item_on_cheaper_level(self):
        # Without a penalty, A01-B01-L3 is the nearest. With 300 cm on level 3, A01-B02-L1 is nearer.
        layout = {loc.loc_id: loc for loc in (bay(3, 1), bay(1, 2))}
        items = {"a": ("AMB", False), "b": ("AMB", False)}
        f = Counter(a=5, b=1)
        plain = turnover(layout, items, {}, f, Params())
        penal = turnover(layout, items, {}, f, Params(level_cm={3: 300}))
        self.assertEqual(plain["a"], "A01-B01-L3")
        self.assertEqual((penal["a"], penal["b"]), ("A01-B02-L1", "A01-B01-L3"))

    def test_bad_level_cm_exits_2(self):
        for text in ("x", "1:0,1:5", "0:10", "2:-5", "2", ""):
            with self.assertRaises(InputError, msg=text):
                parse_level_cm(text)
        self.assertEqual(parse_level_cm("1:0,3:150"), {1: 0, 3: 150})
        tmp, paths = v2_sample()
        with tmp, contextlib.redirect_stderr(io.StringIO()) as err:
            code = main(["optimize", "--layout", paths[0], "--items", paths[1], "--slots", paths[2],
                         "--orders", paths[3], "--out", os.path.join(tmp.name, "o"), "--level-cm", "3=150"])
        self.assertEqual(code, 2)
        self.assertIn("--level-cm", err.getvalue())

    def test_bad_level_value_is_input_error_with_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = write_files(tmp, (LAYOUT_HEAD + ["level"], [("A01-B01", 1, 1, "AMB", 1), ("A01-B02", 1, 2, "AMB", "x")]),
                                (ITEMS_HEAD, [("a", "AMB", 0)]), [], (ORDERS_HEAD, []))
            with self.assertRaises(InputError) as cm:
                load(*paths)
            self.assertIn("layout.csv line 3", str(cm.exception))

    def test_holdout_reduction_still_reported(self):
        tmp, paths = v2_sample()
        with tmp:
            run = optimize(*paths, os.path.join(tmp.name, "out"), params=Params(level_cm={1: 0, 2: 0, 3: 150}))
            hold = run["sim"][1]
            self.assertEqual(hold["set"], "holdout")
            self.assertGreater(hold["reduction_pct"], Decimal("0"))
            self.assertIn("holdout", run["text"])
            self.assertIn("Level penalty (cm per pick): 1:0, 2:0, 3:150", run["text"])


class SampleV2Test(unittest.TestCase):
    def read(self, folder, name):
        with open(os.path.join(folder, name), encoding="utf-8") as fh:  # text mode: CRLF does not matter
            return fh.read()

    def test_committed_samples_match_the_generator(self):
        for v2, folder in ((False, SAMPLE_DIR), (True, SAMPLE_DIR + "_v2")):
            with tempfile.TemporaryDirectory() as tmp:
                sample.generate(tmp, 3, v2=v2)
                for name in ("layout.csv", "items.csv", "current_slots.csv", "orders.csv", "planted.json"):
                    self.assertEqual(self.read(tmp, name), self.read(folder, name), (v2, name))


if __name__ == "__main__":
    unittest.main()
