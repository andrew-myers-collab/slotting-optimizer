import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path

from slotting.cli import main
from slotting.core import load, run_checks
from tests.helpers import write_inputs

LAYOUT = [("A01-B01", 1, 1, "AMB"), ("A01-B02", 1, 2, "AMB"), ("A02-B01", 2, 1, "AMB"),
          ("A02-B02", 2, 2, "AMB"), ("A03-B01", 3, 1, "COLD")]
ITEMS = [("I1", "AMB", 0), ("I2", "AMB", 0), ("C1", "COLD", 0)]
SLOTS = [("I1", "A01-B01"), ("I2", "A01-B02"), ("C1", "A03-B01")]
ORDERS = [("O1", "2026-01-01", "I1"), ("O2", "2026-01-02", "I2")]


class ChecksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_case(self, layout=LAYOUT, items=ITEMS, slots=SLOTS, orders=ORDERS):
        paths = write_inputs(self.tmp.name, layout, items, slots, orders)
        res = run_checks(load(*paths))
        args = ["check", "--layout", paths[0], "--items", paths[1], "--slots", paths[2], "--orders", paths[3]]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = main(args)
            opt_code = main(["optimize"] + args[1:] + ["--out", os.path.join(self.tmp.name, "out")])
        return res, code, opt_code

    def codes(self, res):
        return [f.code for f in res.findings]

    def test_clean_input(self):
        res, code, opt = self.run_case()
        self.assertEqual(res.findings, [])
        self.assertEqual((code, opt), (0, 0))

    def test_slt001_zone_mismatch(self):
        res, code, opt = self.run_case(slots=[("I1", "A01-B01"), ("I2", "A01-B02"), ("C1", "A02-B01")])
        self.assertEqual(self.codes(res), ["SLT001"])
        self.assertEqual((code, opt), (0, 0))
        moved = Path(self.tmp.name, "out", "proposed_slots.csv").read_text()
        self.assertIn("C1,A03-B01", moved)  # the optimizer fixes it

    def test_slt002_shared_location(self):
        res, code, opt = self.run_case(slots=[("I1", "A01-B01"), ("I2", "A01-B01"), ("C1", "A03-B01")])
        self.assertIn("SLT002", self.codes(res))
        self.assertEqual((code, opt), (2, 2))

    def test_slt003_unknown_item(self):
        res, code, _ = self.run_case(orders=ORDERS + [("O3", "2026-01-03", "ZZZ")])
        self.assertEqual(self.codes(res), ["SLT003"])
        self.assertEqual(res.unknown_lines, 1)
        self.assertEqual(code, 0)

    def test_slt004_capacity(self):
        res, code, opt = self.run_case(items=ITEMS + [("C2", "COLD", 0)])
        self.assertIn("SLT004", self.codes(res))
        self.assertEqual((code, opt), (2, 2))

    def test_slt005_locked_without_slot(self):
        res, code, opt = self.run_case(items=ITEMS + [("I3", "AMB", 1)])
        self.assertEqual(self.codes(res), ["SLT005"])
        self.assertEqual((code, opt), (2, 2))

    def test_slt006_unslotted(self):
        res, code, opt = self.run_case(items=ITEMS + [("I3", "AMB", 0)])
        self.assertEqual(self.codes(res), ["SLT006"])
        self.assertEqual((code, opt), (0, 0))
        moved = Path(self.tmp.name, "out", "moves.csv").read_text()
        self.assertIn("I3,,", moved)  # placed, from location empty

    def test_slt007_unknown_location(self):
        res, code, opt = self.run_case(slots=[("I1", "A01-B01"), ("I2", "Z99-B99"), ("C1", "A03-B01")])
        self.assertIn("SLT007", self.codes(res))
        self.assertEqual((code, opt), (2, 2))

    def test_bad_file_exit_2(self):
        with contextlib.redirect_stderr(io.StringIO()):
            code = main(["check", "--layout", "missing.csv", "--items", "x", "--slots", "y", "--orders", "z"])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
