"""Helpers for the round 1 tests: CSV files with optional columns, a cached v2 sample, output hashes."""
import csv
import hashlib
import os
import tempfile

from slotting import sample

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SAMPLE_DIR = os.path.join(ROOT, "sample_data")
NAMES = ("layout.csv", "items.csv", "current_slots.csv", "orders.csv")
LAYOUT_HEAD = ["location_id", "aisle", "bay", "zone"]
ITEMS_HEAD = ["item", "zone", "locked"]
ORDERS_HEAD = ["order_id", "order_date", "item"]


def write_csv(folder, name, header, rows):
    path = os.path.join(folder, name)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)
    return path


def write_files(folder, layout, items, slots, orders):
    """Each of layout, items and orders is (header, rows); slots is a list of (item, location). Return 4 paths."""
    return [write_csv(folder, NAMES[0], *layout), write_csv(folder, NAMES[1], *items),
            write_csv(folder, NAMES[2], ["item", "location_id"], slots), write_csv(folder, NAMES[3], *orders)]


def sample_paths(folder):
    return [os.path.join(folder, n) for n in NAMES]


def v2_sample():
    """Generate the seed-3 v2 sample in a temp folder. Return (TemporaryDirectory, paths)."""
    tmp = tempfile.TemporaryDirectory()
    sample.generate(tmp.name, 3, v2=True)
    return tmp, sample_paths(tmp.name)


def output_hash(folder):
    """SHA-256 over the four output files read in text mode, so CRLF does not matter."""
    h = hashlib.sha256()
    for name in ("proposed_slots.csv", "moves.csv", "simulation.csv", "report.txt"):
        with open(os.path.join(folder, name), encoding="utf-8") as fh:
            h.update(fh.read().replace("\r\n", "\n").encode("utf-8"))
    return h.hexdigest()
