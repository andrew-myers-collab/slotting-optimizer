# slotting-optimizer

[![ci](https://github.com/andrew-myers-collab/slotting-optimizer/actions/workflows/ci.yml/badge.svg)](https://github.com/andrew-myers-collab/slotting-optimizer/actions/workflows/ci.yml)

## Problem

In many pick warehouses, fast-moving items sit far from the dock, and items that ship together sit in different aisles. Pickers walk too far. This tool reads order history and a single-level rack layout, proposes new pick locations, and simulates the walking distance before and after. The test uses orders that the optimizer did not see (a holdout set), so the saving is not measured on the same data that produced the plan.

## Quick start

Python 3.10 or later, standard library only. No install step.

```
python -m slotting demo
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
SLT001 zone mismatch (warning, fixed unless locked), SLT002 shared location (error), SLT003 unknown order item (warning, line skipped), SLT004 zone capacity (error), SLT005 locked item with no slot (error), SLT006 unslotted item (warning, the optimizer places it), SLT007 location not in the layout (error).

Orders are sorted by (`order_date`, `order_id`). The first `floor(train_share * count)` are the train set. `f_i` is the number of train lines of item i.

- **SLT010 Turnover.** Locked items and their locations are removed. Per zone, free locations are sorted by `(x + y, aisle, bay)` and items by `(f desc, item id)`. The n-th item takes the n-th location. Items with `f = 0` take the farthest locations.
- **SLT011 Swap refinement.** Up to 5 passes. For each of the top 30 non-locked items, test a move to every free location, or a swap with the non-locked item there, among the 60 locations nearest the dock in the same zone. The gain is the change in train distance over orders that contain either item. Apply the best test if it saves at least 1 cm (ties: lowest location id). Stop after a pass with no change. This step catches affinity: items that ship together end up in the same aisle.
- **SLT012 Budget mode** (`--max-moves M`), in place of SLT010 and SLT011. Start from the current layout. Unslotted items and zone mismatches go first to the nearest free location in their zone; they count against M. Then repeat up to M times: over the top 20 non-locked items, apply the single move or swap with the largest train gain (at least 1 cm), as long as the number of items away from their current location stays at or below M. Ties: lowest item id, then lowest location id.

Invariants checked by tests: locked items never move (SLT013), no item leaves its zone (SLT014), no two items share a location, and every item ends on one location.

## Why a holdout set

The optimizer fits the plan to the train orders. A saving measured on those same orders is optimistic, because the plan has seen them. The holdout set is the later 30% of orders by date. The optimizer never reads it, so its reduction is a fairer estimate of what a new month of orders would show. On the sample, train shows 29.8% and holdout 27.0%.

## Design notes

- Standard library only. Distances are integers; meters and percentages use `Decimal` with ROUND_HALF_UP.
- The swap search scores a test by recomputing only the train orders that contain the two items, so the full demo runs in seconds.
- The generator uses `random.Random(seed)` for every random step. The same seed gives byte-identical files. `planted.json` lists the planted facts (hot items far from the dock, 8 affinity pairs at least 3 aisles apart, dead items on the nearest spots, 3 locked items, one COLD item on an AMB location, 4 unknown order lines).
- "Rank" in `planted.json` is the Zipf rank used to draw lines. Affinity partners add lines, so a measured line count can differ from the rank order.

## Limits

- One level, one front cross aisle, return routing only. No shelf height, weight, cube, replenishment, batching, waves, or labor time.
- One pick per order line; quantity is ignored.
- In budget mode, if M is smaller than the number of required fixes (SLT001, SLT006), the extra fixes are not done and `report.txt` lists them. An unslotted item can then stay unslotted.
- The model has no real WMS connection. It reads CSV files only.
- The sample saving comes from planted, synthetic data. It is not evidence of a saving in any real warehouse.

## Reference

R. de Koster, T. Le-Duc, and K. J. Roodbergen, "Design and control of warehouse order picking: a literature review", European Journal of Operational Research 182(2), 2007, pp. 481-501. Source for the return routing policy and turnover-based storage.

All data is synthetic.

## License

MIT. See [LICENSE](LICENSE).
