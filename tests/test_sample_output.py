import csv
import filecmp
import json
import os
import tempfile
import unittest
from collections import Counter
from decimal import Decimal

from slotting import sample
from slotting.cli import optimize
from slotting.core import Params, group_orders, load, order_distance, run_checks, split_orders
from slotting.simulate import meters, reduction

FILES = ["layout.csv", "items.csv", "current_slots.csv", "orders.csv", "planted.json"]


def read(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


class SampleRunTest(unittest.TestCase):
    """Generate the seed-3 sample once and run the full and the 30-move plan."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.src = os.path.join(cls.tmp.name, "sample")
        cls.planted = sample.generate(cls.src, 3)
        cls.inputs = [os.path.join(cls.src, n) for n in FILES[:4]]
        cls.data = load(*cls.inputs)
        cls.checks = run_checks(cls.data)
        cls.full = optimize(*cls.inputs, os.path.join(cls.tmp.name, "full"))
        cls.bud = optimize(*cls.inputs, os.path.join(cls.tmp.name, "budget"), max_moves=30)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def loc(self, lid):
        return self.data.layout[lid]

    # ---- sample ----
    def test_same_seed_same_files(self):
        other = os.path.join(self.tmp.name, "again")
        sample.generate(other, 3)
        for name in FILES:
            self.assertTrue(filecmp.cmp(os.path.join(self.src, name), os.path.join(other, name), shallow=False), name)
        diff = os.path.join(self.tmp.name, "seed4")
        sample.generate(diff, 4)
        self.assertFalse(filecmp.cmp(os.path.join(self.src, "orders.csv"), os.path.join(diff, "orders.csv"), shallow=False))

    def test_sample_sizes(self):
        self.assertEqual(len(self.data.layout), 160)
        cold = [loc for loc in self.data.layout.values() if loc.zone == "COLD"]
        self.assertEqual(len(cold), 10)
        self.assertTrue(all(loc.aisle == 8 and loc.bay <= 10 for loc in cold))
        self.assertEqual(len(self.data.items), 120)
        self.assertEqual(sum(1 for z, _ in self.data.items.values() if z == "COLD"), 6)
        self.assertEqual(len({r[0] for r in self.data.order_rows}), 2000)
        days = {r[1] for r in self.data.order_rows}
        self.assertEqual((min(days), max(days)), ("2026-01-01", "2026-02-28"))

    def test_planted_facts(self):
        p = self.planted
        for e in p["top12_amb"]:
            loc = self.loc(e["location"])
            self.assertTrue(loc.aisle == 7 or (loc.aisle == 8 and loc.bay >= 11), e)
        for e in p["locked"]:
            self.assertEqual(self.loc(e["location"]).aisle, 8)
            self.assertTrue(self.data.items[e["item"]][1])
        self.assertEqual(sum(lk for _, lk in self.data.items.values()), 3)
        for pair in p["affinity_pairs"]:
            a, b = (self.loc(lid).aisle for lid in pair["locations"])
            self.assertGreaterEqual(abs(a - b), 3)
        lines = Counter(r[2] for r in self.data.order_rows)
        for item in p["dead_items"]:
            loc = self.loc(self.checks.slots[item])
            self.assertTrue(loc.aisle <= 2 and loc.bay <= 5)
            self.assertEqual(lines[item], 0)
        self.assertEqual(len(p["dead_items"]), 10)
        self.assertEqual(len(p["empty_locations"]), 40)
        self.assertEqual(len(set(self.data.layout) - set(self.checks.slots.values())), 40)
        near_front = [lid for lid in p["empty_locations"] if self.loc(lid).aisle <= 3 and self.loc(lid).bay >= 6]
        self.assertGreater(len(near_front), 20)
        codes = Counter(f.code for f in self.checks.findings)
        self.assertEqual(codes, Counter(SLT001=1, SLT003=1))
        self.assertEqual(self.checks.unknown_lines, 4)
        with open(os.path.join(self.src, "planted.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), p)

    def test_holdout_targets(self):
        full = self.full["sim"][1]
        bud = self.bud["sim"][1]
        self.assertEqual(full["set"], "holdout")
        self.assertGreaterEqual(full["reduction_pct"], Decimal("20.0"))
        self.assertGreaterEqual(bud["reduction_pct"], Decimal("10.0"))
        self.assertLessEqual(len(self.bud["plan"].moves), 30)

    # ---- invariants ----
    def test_slt013_locked_never_move(self):
        for run in (self.full, self.bud):
            for item, (_, locked) in self.data.items.items():
                if locked:
                    self.assertEqual(run["plan"].slots[item], self.checks.slots[item])

    def test_slt014_no_item_leaves_zone(self):
        for item, lid in self.full["plan"].slots.items():
            self.assertEqual(self.loc(lid).zone, self.data.items[item][0], item)
        for item, lid in self.bud["plan"].slots.items():
            # In budget mode an item may only change location within its own zone.
            if lid != self.checks.slots.get(item):
                self.assertEqual(self.loc(lid).zone, self.data.items[item][0], item)

    def test_no_shared_location_and_all_placed(self):
        for run in (self.full, self.bud):
            slots = run["plan"].slots
            self.assertEqual(len(set(slots.values())), len(slots))
            self.assertEqual(set(slots), set(self.data.items))

    def test_budget_never_exceeds_m_on_sample(self):
        for m in (0, 3):
            plan = optimize(*self.inputs, os.path.join(self.tmp.name, f"m{m}"), max_moves=m)["plan"]
            self.assertLessEqual(len(plan.moves), m)

    def test_optimizer_sees_train_only(self):
        grouped = group_orders(self.data.order_rows, self.data.items)
        train, hold = split_orders(grouped, 0.7)
        self.assertEqual((len(train), len(hold)), (1400, 600))
        self.assertEqual(self.full["sim"][0]["orders"], 1400)
        self.assertEqual(self.full["sim"][0]["lines"], sum(len(grouped[k][1]) for k in train))

    # ---- simulation ----
    def test_before_equals_sum_of_routes(self):
        grouped = group_orders(self.data.order_rows, self.data.items)
        _, hold = split_orders(grouped, 0.7)
        total = sum(order_distance(grouped[k][1], self.checks.slots, self.data.layout, Params()) for k in hold)
        self.assertEqual(self.full["sim"][1]["before_cm"], total)
        self.assertEqual(self.full["sim"][1]["before_m"], meters(total))

    def test_reduction_formula(self):
        self.assertEqual(reduction(1000, 750), Decimal("25.0"))
        self.assertEqual(reduction(3, 2), Decimal("33.3"))
        self.assertEqual(reduction(2000, 1999), Decimal("0.1"))  # 0.05 rounds half up
        self.assertEqual(reduction(0, 0), Decimal("0.0"))
        self.assertEqual(meters(12345), Decimal("123.45"))
        self.assertEqual(meters(5, 2), Decimal("0.03"))
        r = self.full["sim"][1]
        self.assertEqual(r["reduction_pct"], reduction(r["before_cm"], r["after_cm"]))

    def test_shorter_equal_longer_add_up(self):
        for r in self.full["sim"] + self.bud["sim"]:
            self.assertEqual(r["shorter"] + r["equal"] + r["longer"], r["orders"])

    # ---- output ----
    def test_csv_columns_exact(self):
        out = os.path.dirname(self.full["paths"]["moves.csv"])
        expect = {
            "proposed_slots.csv": "item,location_id",
            "moves.csv": "item,from_location,to_location,train_lines,reason",
            "simulation.csv": "set,orders,lines,before_m,after_m,before_mean_order_m,after_mean_order_m,"
                              "before_mean_line_m,after_mean_line_m,reduction_pct,shorter,equal,longer",
        }
        for name, header in expect.items():
            with open(os.path.join(out, name), encoding="utf-8") as fh:
                self.assertEqual(fh.readline().strip(), header)
        self.assertTrue(os.path.exists(os.path.join(out, "report.txt")))

    def test_moves_list_exactly_changed_items(self):
        for run, reasons in ((self.full, {"TURNOVER", "SWAP"}), (self.bud, {"BUDGET"})):
            rows = read(run["paths"]["moves.csv"])
            proposed = {r["item"]: r["location_id"] for r in read(run["paths"]["proposed_slots.csv"])}
            changed = {i for i, lid in proposed.items() if lid != self.checks.slots.get(i)}
            self.assertEqual({r["item"] for r in rows}, changed)
            self.assertLessEqual({r["reason"] for r in rows}, reasons)
            for r in rows:
                self.assertEqual(r["from_location"], self.checks.slots.get(r["item"], ""))
                self.assertEqual(r["to_location"], proposed[r["item"]])


if __name__ == "__main__":
    unittest.main()
