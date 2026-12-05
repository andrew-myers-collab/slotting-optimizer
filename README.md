# slotting-optimizer

[![ci](https://github.com/andrew-myers-collab/slotting-optimizer/actions/workflows/ci.yml/badge.svg)](https://github.com/andrew-myers-collab/slotting-optimizer/actions/workflows/ci.yml)

## Problem

In many pick warehouses, fast-moving items sit far from the dock, and items that ship together sit in different aisles. Pickers walk too far. This tool reads order history and a rack layout (one level by default, optional levels), proposes new pick locations, and simulates the walking distance before and after. The test uses orders that the optimizer did not see (a holdout set), so the saving is not measured on the same data that produced the plan.

## Quick start

Python 3.10 or later, standard library only. No install step.

```
python -m slotting demo
python -m slotting demo --extended
python -m unittest discover -s tests -t .
```

Use your own files:

```
python -m slotting check    --layout L.csv --items I.csv --slots S.csv --orders O.csv
python -m slotting optimize --layout L.csv --items I.csv --slots S.csv --orders O.csv --out plan
python -m slotting optimize ... --out plan30 --max-moves 30
python -m slotting generate-sample --out sample_data --seed 3
```

Optional `optimize` flags: `--train-share 0.7`, `--pitch-cm 400`, `--bay-cm 120`, `--front-cm 300`.
Round 1 flags (all optional, see "Commands for rack levels, fit, quantity and fixes"): `--level-cm`, `--heavy-kg` with `--heavy-max-level` (also on `check`), `--replen-cm`, `--fixes-outside-budget`.
Exit codes: 0 is OK; 2 is an input or validation error (SLT002, SLT004, SLT005, SLT007, bad file).

Outputs per run: `proposed_slots.csv`, `moves.csv` (`item,from_location,to_location,train_lines,reason`), `simulation.csv`, `report.txt`.

## Sample output

Real output of `python -m slotting demo` (seed 3, synthetic data):

```
Layout: 160 locations in 8 aisles (AMB 150, COLD 10); 120 items; 2000 orders
Travel model: return routing from the dock (0,0) along the front cross aisle: distance = 2*X + 2*sum(deepest y per visited aisle)
SLT warnings: 2
  SLT001 WARNING: COLD item DEMO-3023 is on AMB location A04-B17 (the optimizer fixes it)
  SLT003 WARNING: 4 order line(s) with unknown item skipped: DEMO-9901, DEMO-9902, DEMO-9903, DEMO-9904

Full plan (SLT010 + SLT011)
  set      orders  before m/order  after m/order  reduction %
  train      1400          123.28          86.50         29.8
  holdout     600          122.06          89.12         27.0
  Moves: 116
  5 largest moves by train_lines:
    DEMO-3072   A08-B12 -> A02-B01  lines  224  SWAP
    DEMO-3094   A07-B14 -> A01-B01  lines  185  SWAP
    DEMO-3091   A08-B11 -> A01-B02  lines  155  SWAP
    DEMO-3052   A08-B15 -> A02-B02  lines  112  SWAP
    DEMO-3053   A07-B04 -> A01-B03  lines  110  SWAP

Budget plan (SLT012, --max-moves 30)
  set      orders  before m/order  after m/order  reduction %
  train      1400          123.28          95.84         22.3
  holdout     600          122.06          97.52         20.1
  Moved items: 30
```

The demo then lists the written files under `demo_out/`. It runs in about 3 to 4 seconds.

## Commands for rack levels, fit, quantity and fixes

Every item here is optional. With no new column and no new flag, all output files and the demo text are byte-identical to the earlier version. A bad value in a new column is an input error (exit 2) with the file and line.

```
python -m slotting generate-sample --out sample_data_v2 --seed 3 --v2     # 3 levels, cube, weight, qty, slot_units
python -m slotting check    ... --heavy-kg 15 --heavy-max-level 2
python -m slotting optimize ... --level-cm "1:0,2:0,3:150" --heavy-kg 15 --heavy-max-level 2
python -m slotting optimize ... --replen-cm 2000
python -m slotting optimize ... --max-moves 5 --fixes-outside-budget
```

**Rack levels.** `layout.csv` column `level` (integer 1 or more, blank means 1). Two levels of one bay are two locations with unique IDs and the same aisle and bay. `--level-cm "1:0,2:0,3:150"` gives extra walk-equivalent cm per pick by level (a missing level costs 0).

```
distance(order) = route distance + 2 * sum over picks of penalty(level)
location sort key = (x + y + penalty, aisle, bay, level)
```

An item that appears twice in one order counts once. The sort key drives SLT010 and the candidate list of SLT011 and SLT012.

**Cube and weight fit.** `items.csv` columns `cube_cm3`, `weight_kg`; `layout.csv` columns `max_cube_cm3`, `max_weight_kg`. A blank limit means no limit, and a blank item value never blocks. An item fits a location when cube <= max cube and weight <= max weight. With `--heavy-kg H --heavy-max-level L` (both are required together), an item with weight >= H is heavy and fits only levels <= L. Every assignment, move, and swap tests fit. In the full plan, each item takes the nearest free location where it fits, and a choice is kept only if every item not yet placed can still be matched to a fitting location. New checks:

- SLT015 error: an item fits no location in its zone.
- SLT016 warning: the current location of an item does not fit. The optimizer fixes it unless the item is locked (same as SLT001).
- SLT017 error: a zone cannot hold its non-locked items by fit. The check is greedy: largest cube first, each item takes the tightest free fitting location. It can reject a zone that a better matching could still fill.
- SLT004 counts a free location only if some non-locked item of the zone fits it.

**Quantity and replenishment (report only).** `orders.csv` column `qty` (integer 1 or more, blank means 1). `items.csv` column `slot_units` (units a pick face holds). Per set, `replenishments(item) = ceil(sum of qty / slot_units)`, summed over items that have `slot_units`. `simulation.csv` gets a `units` column when `orders.csv` has `qty`, and a `replenishments` column when `items.csv` has `slot_units`. The plan does not change unless you give `--replen-cm C` (full plan only; it needs `slot_units`). Then the item weight in SLT010 and the SLT011 candidate order becomes:

```
weight(item) = f + replenishments(item) * C / mean order distance
```

`f` is the train line count. `replenishments` uses train quantity. The mean order distance is the mean train route distance in cm under the current layout. The swap step (SLT011) still scores moves by distance only, so it can undo part of the SLT010 order.

**Fixes outside the budget.** `optimize --max-moves M --fixes-outside-budget`. SLT001, SLT006, and SLT016 fixes are applied first and do not count against M. M then counts only improvement moves, that is, items away from their location after the fixes. `report.txt` prints `fixes N (outside budget)` and `improvement moves K`. `moves.csv` marks the fixes with reason `FIX`. Without the flag, the earlier rule applies.

## The travel model

One rack level, parallel aisles, one cross aisle at the front. The dock is at (0, 0). The picker uses return routing: walk along the front cross aisle to the farthest aisle with a pick, and into each visited aisle up to the deepest pick and back.

```
   y
   ^   aisle 1   aisle 2   aisle 3
   |    |   |     |   |     |   |
   |    | * |     |   |     |   |    * = pick (deepest pick per aisle sets Ymax)
   |    | | |     |   |     | * |
   |    | | |     |   |     | | |
   |    | | |     |   |     | * |
   |    |_|_|_____|___|_____|_|_|
   |  <-- front cross aisle -->  
   D (dock, 0,0) ---------------------> x
```

Coordinates: `x = (aisle - 1) * pitch`, `y = front + (bay - 1) * bay_width`, defaults 400, 300, 120 cm.

`distance = 2 * X + 2 * sum over visited aisles of Ymax`, where `X = (max visited aisle - 1) * pitch`.
All distances are integer centimeters. An item that appears twice in one order counts once.

Worked examples (each one is a unit test):

| Picks (aisle, bay) | X | Ymax per aisle | Distance (cm) |
|---|---|---|---|
| (1, 1) | 0 | 300 | 0 + 2*300 = 600 |
| (3, 5), (3, 2) | 800 | aisle 3: 780 | 1600 + 1560 = 3160 |
| (3, 5), (3, 2), (1, 10) | 800 | aisle 3: 780, aisle 1: 1380 | 1600 + 2*(780 + 1380) = 5920 |

## Algorithm

Checks run first (`check` runs only these):
SLT001 zone mismatch (warning, fixed unless locked), SLT002 shared location (error), SLT003 unknown order item (warning, line skipped), SLT004 zone capacity (error), SLT005 locked item with no slot (error), SLT006 unslotted item (warning, the optimizer places it), SLT007 location not in the layout (error). With cube, weight, or heavy rules: SLT015 item fits no location (error), SLT016 current location does not fit (warning, fixed unless locked), SLT017 zone cannot hold its items by fit (error).

Orders are sorted by (`order_date`, `order_id`). The first `floor(train_share * count)` are the train set. `f_i` is the number of train lines of item i.

- **SLT010 Turnover.** Locked items and their locations are removed. Per zone, free locations are sorted by `(x + y + level penalty, aisle, bay, level)` and items by `(f desc, item id)`. The n-th item takes the n-th location. Items with `f = 0` take the farthest locations.
- **SLT011 Swap refinement.** Up to 5 passes. For each of the top 30 non-locked items, test a move to every free location, or a swap with the non-locked item there, among the 60 locations nearest the dock in the same zone. The gain is the change in train distance over orders that contain either item. Apply the best test if it saves at least 1 cm (ties: lowest location id). Stop after a pass with no change. This step catches affinity: items that ship together end up in the same aisle.
- **SLT012 Budget mode** (`--max-moves M`), in place of SLT010 and SLT011. Start from the current layout. Unslotted items and zone mismatches go first to the nearest free location in their zone; they count against M. Then repeat up to M times: over the top 20 non-locked items, apply the single move or swap with the largest train gain (at least 1 cm), as long as the number of items away from their current location stays at or below M. Ties: lowest item id, then lowest location id.

Invariants checked by tests: locked items never move (SLT013), no item leaves its zone (SLT014), no two items share a location, and every item ends on one location.

## Sample output for rack levels, fit, quantity and fixes

Real output of `python -m slotting demo --extended` (the added section; the first part is the text above). It uses the synthetic v2 sample (`sample_data_v2/`): 3 levels, cube, weight, quantity, and 2 heavy items planted on level 3. The v2 sample has the same items, orders, and aisle and bay positions as the seed-3 sample.

```
Extended: v2 sample with 3 levels, cube, weight, quantity (--level-cm 1:0,2:0,3:150, --heavy-kg 15, --heavy-max-level 2)

Full plan with levels and fit
  SLT016 WARNING: item DEMO-3045 does not fit its current location A05-B02-L3 (the optimizer fixes it)
  SLT016 WARNING: item DEMO-3089 does not fit its current location A07-B18-L3 (the optimizer fixes it)
  set      orders  before m/order  after m/order  reduction %
  train      1400          125.07          75.63         39.5
  holdout     600          123.73          75.97         38.6
  Moves: 117; replenishments train/holdout: 771/353

Full plan with --replen-cm 2000
  set      orders  before m/order  after m/order  reduction %
  train      1400          125.07          75.70         39.5
  holdout     600          123.73          76.12         38.5
  Moves: 117; replenishments train/holdout: 771/353

Budget plan, --max-moves 5 --fixes-outside-budget
  set      orders  before m/order  after m/order  reduction %
  train      1400          125.07         114.65          8.3
  holdout     600          123.73         112.07          9.4
  Moves: 7; replenishments train/holdout: 771/353
  fixes 3 (outside budget); improvement moves 5
```

(The two SLT016 lines repeat for each run and are shortened here.) These numbers come from synthetic data. They do not show a saving in any real warehouse.

## Why a holdout set

The optimizer fits the plan to the train orders. A saving measured on those same orders is optimistic, because the plan has seen them. The holdout set is the later 30% of orders by date. The optimizer never reads it, so its reduction is a fairer estimate of what a new month of orders would show. On the sample, train shows 29.8% and holdout 27.0%.

## Design notes

- Standard library only. Distances are integers; meters and percentages use `Decimal` with ROUND_HALF_UP.
- The swap search scores a test by recomputing only the train orders that contain the two items, so the full demo runs in seconds.
- The generator uses `random.Random(seed)` for every random step. The same seed gives byte-identical files. `planted.json` lists the planted facts (hot items far from the dock, 8 affinity pairs at least 3 aisles apart, dead items on the nearest spots, 3 locked items, one COLD item on an AMB location, 4 unknown order lines).
- "Rank" in `planted.json` is the Zipf rank used to draw lines. Affinity partners add lines, so a measured line count can differ from the rank order.

## Limits

- One front cross aisle, return routing only. A rack level adds a fixed walk-equivalent cost per pick; there is no lift or reach model. No batching, waves, or labor time.
- Quantity only feeds the replenishment report and the optional `--replen-cm` weight. A replenishment trip costs the same wherever the item sits, and `--replen-cm` does not work with `--max-moves`.
- Fit knows cube, weight, and the heavy-level rule only. SLT017 is a greedy check and can reject a zone that a better matching could fill.
- In budget mode without `--fixes-outside-budget`, if M is smaller than the number of required fixes (SLT001, SLT006, SLT016), the extra fixes are not done and `report.txt` lists them. An unslotted item can then stay unslotted.
- The model has no real WMS connection. It reads CSV files only.
- The sample saving comes from planted, synthetic data. It is not evidence of a saving in any real warehouse.

## Reference

R. de Koster, T. Le-Duc, and K. J. Roodbergen, "Design and control of warehouse order picking: a literature review", European Journal of Operational Research 182(2), 2007, pp. 481-501. Source for the return routing policy and turnover-based storage.

All data is synthetic.

## License

MIT. See [LICENSE](LICENSE).
