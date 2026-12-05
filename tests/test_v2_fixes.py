import contextlib
import csv
import io
import os
import tempfile
import unittest
from decimal import Decimal

from slotting.cli import main, optimize
from slotting.core import InputError, Params, load
from tests.helpers2 import SAMPLE_DIR, output_hash, sample_paths, v2_sample

# SHA-256 of the four output files for the committed seed-3 sample, taken before round 1 (no new flag set).
FULL_HASH = "6bd24e11d84eef99ac7d044ddec9a91055b65a2d7ef03dd910e4b4a979abb475"
BUDGET_HASH = "2540b80354d6b1473c0fae6920c53e297b424ac1482c556bd986555d02a0cda5"


def reasons(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return [r["reason"] for r in csv.DictReader(fh)]


class FixesOutsideBudgetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.paths = sample_paths(SAMPLE_DIR)
        cls.data = load(*cls.paths)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_plan(self, name, m, flag=True):
        return optimize(*self.paths, os.path.join(self.tmp.name, name), max_moves=m, fixes_outside=flag)

    def test_all_fixes_done_with_zero_moves(self):
        run = self.run_plan("m0", 0)
        plan = run["plan"]
        self.assertEqual((plan.fixes, plan.improvements), (1, 0))
        self.assertEqual(plan.skipped, [])
        cold = [i for i, (z, _) in self.data.items.items() if run["data"].layout[run["checks"].slots[i]].zone != z]
        self.assertEqual(len(cold), 1)  # the sample has one SLT001 item
        self.assertEqual(self.data.layout[plan.slots[cold[0]]].zone, "COLD")
        self.assertEqual(len(plan.moves), 1)
        # Without the flag, the same budget does nothing and the fix is skipped.
        plain = self.run_plan("plain0", 0, flag=False)["plan"]
        self.assertEqual((plain.moves, plain.skipped), ([], cold))

    def test_improvement_moves_stay_within_budget(self):
        for m in (1, 5, 12):
            plan = self.run_plan(f"m{m}", m)["plan"]
            improved = [r for r in plan.moves if r[4] == "BUDGET"]
            self.assertEqual(len(improved), plan.improvements, m)
            self.assertLessEqual(plan.improvements, m)
            self.assertEqual(plan.fixes, 1)

    def test_report_lines(self):
        run = self.run_plan("rep", 5)
        lines = run["text"].splitlines()
        self.assertIn("fixes 1 (outside budget)", lines)
        self.assertIn(f"improvement moves {run['plan'].improvements}", lines)
        self.assertLess(lines.index("fixes 1 (outside budget)"), lines.index(f"improvement moves {run['plan'].improvements}"))
        # Without the flag the lines do not appear.
        self.assertNotIn("improvement moves", self.run_plan("rep2", 5, flag=False)["text"])

    def test_default_unchanged_on_the_sample(self):
        full = optimize(*self.paths, os.path.join(self.tmp.name, "full"))
        budget = optimize(*self.paths, os.path.join(self.tmp.name, "budget"), max_moves=30)
        self.assertEqual(output_hash(os.path.dirname(full["paths"]["report.txt"])), FULL_HASH)
        self.assertEqual(output_hash(os.path.dirname(budget["paths"]["report.txt"])), BUDGET_HASH)

    def test_flag_needs_max_moves(self):
        with self.assertRaises(InputError):
            optimize(*self.paths, os.path.join(self.tmp.name, "x"), fixes_outside=True)
        with contextlib.redirect_stderr(io.StringIO()):
            code = main(["optimize", "--layout", self.paths[0], "--items", self.paths[1], "--slots", self.paths[2],
                         "--orders", self.paths[3], "--out", os.path.join(self.tmp.name, "y"),
                         "--fixes-outside-budget"])
        self.assertEqual(code, 2)

    def test_slt016_fixes_do_not_count(self):
        tmp, paths = v2_sample()
        with tmp:
            params = Params(heavy_kg=Decimal(15), heavy_max_level=2)
            plan = optimize(*paths, os.path.join(tmp.name, "o"), max_moves=0, params=params, fixes_outside=True)["plan"]
            self.assertEqual((plan.fixes, plan.improvements), (3, 0))  # one SLT001 and two SLT016 items
            self.assertEqual(len(plan.moves), 3)


class ExtendedDemoTest(unittest.TestCase):
    def test_extended_demo_adds_lines(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["demo", "--out", tmp, "--extended"]), 0)
        text = out.getvalue()
        self.assertIn("Extended: v2 sample", text)
        self.assertIn("fixes 3 (outside budget); improvement moves 5", text)
        self.assertIn("SLT016 WARNING", text)


if __name__ == "__main__":
    unittest.main()
