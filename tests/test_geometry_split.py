import unittest

from slotting.core import Location, Params, coord, order_distance, route_distance, split_orders

P = Params()


def loc(a, b):
    return Location(f"A{a:02d}-B{b:02d}", a, b, "AMB")


def dist(*ab, params=P):
    layout = {loc(a, b).loc_id: loc(a, b) for a, b in ab}
    slots = {f"I{k}": lid for k, lid in enumerate(layout)}
    return order_distance(list(slots), slots, layout, params)


class GeometryTest(unittest.TestCase):
    def test_coordinates(self):
        self.assertEqual(coord(loc(3, 7), P), (800, 1020))
        self.assertEqual(coord(loc(1, 1), P), (0, 300))

    def test_example_one_pick(self):
        self.assertEqual(dist((1, 1)), 600)

    def test_example_two_picks_same_aisle(self):
        self.assertEqual(dist((3, 5), (3, 2)), 3160)

    def test_example_three_picks(self):
        self.assertEqual(dist((3, 5), (3, 2), (1, 10)), 5920)

    def test_empty_order_is_zero(self):
        self.assertEqual(route_distance([], 400), 0)
        self.assertEqual(order_distance(["NOPE"], {}, {}, P), 0)

    def test_duplicate_item_counts_once(self):
        layout = {"A03-B05": loc(3, 5)}
        slots = {"I1": "A03-B05"}
        self.assertEqual(order_distance(["I1", "I1"], slots, layout, P),
                         order_distance(["I1"], slots, layout, P))

    def test_custom_pitch(self):
        # X = 2 * 300 = 600, Ymax = 780: 1200 + 1560
        self.assertEqual(dist((3, 5), (3, 2), params=Params(pitch=300)), 2760)

    def test_distance_is_integer(self):
        self.assertIsInstance(dist((3, 5), (1, 10)), int)


class SplitTest(unittest.TestCase):
    def orders(self):
        return {"O3": ("2026-01-02", ["A"]), "O1": ("2026-01-02", ["A"]),
                "O9": ("2026-01-01", ["A"]), "O2": ("2026-01-03", ["A"])}

    def test_sort_order(self):
        train, hold = split_orders(self.orders(), 0.5)
        self.assertEqual(train + hold, ["O9", "O1", "O3", "O2"])

    def test_floor_rule(self):
        self.assertEqual(len(split_orders(self.orders(), 0.7)[0]), 2)  # floor(2.8)
        many = {f"O{k:04d}": ("2026-01-01", []) for k in range(2000)}
        self.assertEqual(len(split_orders(many, 0.7)[0]), 1400)

    def test_no_common_order(self):
        train, hold = split_orders(self.orders(), 0.7)
        self.assertFalse(set(train) & set(hold))
        self.assertEqual(len(train) + len(hold), 4)


if __name__ == "__main__":
    unittest.main()
