"""Command line: generate-sample, check, optimize, demo."""
import argparse
import csv
import os
import sys
import time

from decimal import Decimal, InvalidOperation

from . import sample
from .core import (Fit, InputError, Params, group_orders, load, order_distance, parse_level_cm, run_checks,
                   split_orders)
from .optimize import budget_plan, full_plan, replen_rank, train_lines
from .simulate import SIM_COLUMNS, replenishments, simulate_set, table, unit_totals

TRAVEL_MODEL = ("return routing from the dock (0,0) along the front cross aisle: "
                "distance = 2*X + 2*sum(deepest y per visited aisle)")


def _write(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)


def optimize(layout, items, slots, orders, out, max_moves=None, share=0.7, params=Params(),
             replen_cm=None, fixes_outside=False):
    """Run checks, plan, simulate, and write the four output files. Return a summary dict."""
    if fixes_outside and max_moves is None:
        raise InputError("--fixes-outside-budget needs --max-moves")
    if replen_cm is not None and max_moves is not None:
        raise InputError("--replen-cm applies to the full plan only; do not use it with --max-moves")
    if replen_cm is not None and replen_cm < 0:
        raise InputError("--replen-cm must be 0 or more")
    data = load(layout, items, slots, orders)
    if replen_cm is not None and not data.has_slot_units:
        raise InputError(f"{items}: --replen-cm needs the column slot_units")
    fit = Fit(data, params)
    res = run_checks(data, fit)
    if res.errors:
        raise InputError("checks failed:\n" + "\n".join(str(f) for f in res.errors))
    grouped = group_orders(data.order_rows, data.items)
    train_ids, hold_ids = split_orders(grouped, share)
    train = [grouped[k][1] for k in train_ids]
    hold = [grouped[k][1] for k in hold_ids]
    rank = None
    if replen_cm is not None:
        reps = replenishments(unit_totals(data.order_rows, data.qty, train_ids, data.items), data.attrs)
        total = sum(order_distance(o, res.slots, data.layout, params) for o in train)
        rank = replen_rank(train_lines(train), reps, replen_cm, total, len(train))
    if max_moves is None:
        plan = full_plan(data.layout, data.items, res.slots, train, params, fit, rank)
        title = "Full plan (SLT010 turnover + SLT011 swap refinement)"
    else:
        plan = budget_plan(data.layout, data.items, res.slots, train, params, max_moves, fit, fixes_outside)
        title = f"Budget plan (SLT012, --max-moves {max_moves})"
    sim = [simulate_set(name, o, res.slots, plan.slots, data.layout, params)
           for name, o in (("train", train), ("holdout", hold))]
    columns = list(SIM_COLUMNS)
    for r, ids in zip(sim, (train_ids, hold_ids)):
        units = unit_totals(data.order_rows, data.qty, ids, data.items)
        r["units"] = sum(units.values())
        r["replenishments"] = sum(replenishments(units, data.attrs).values())
    if data.qty is not None:
        columns.append("units")
    if data.has_slot_units:
        columns.append("replenishments")

    os.makedirs(out, exist_ok=True)
    paths = {name: os.path.join(out, name) for name in
             ("proposed_slots.csv", "moves.csv", "simulation.csv", "report.txt")}
    _write(paths["proposed_slots.csv"], ["item", "location_id"], sorted(plan.slots.items()))
    _write(paths["moves.csv"], ["item", "from_location", "to_location", "train_lines", "reason"], plan.moves)
    _write(paths["simulation.csv"], columns, [[r[c] for c in columns] for r in sim])

    top = sorted(plan.moves, key=lambda m: (-m[3], m[0]))[:5]
    lines = [title,
             f"Parameters: pitch {params.pitch} cm, bay {params.bay} cm, front {params.front} cm, "
             f"train share {share}"] + _extra_params(params, replen_cm) + [
             f"Travel model: {TRAVEL_MODEL}",
             "Checks:"] + [f"  {f}" for f in res.findings] + [
             "Simulation (holdout orders were not used by the optimizer):", table(sim),
             f"Moved items: {len(plan.moves)}"]
    if plan.fixes is not None:
        lines += [f"fixes {plan.fixes} (outside budget)", f"improvement moves {plan.improvements}"]
    if data.has_slot_units:
        lines.append("Replenishments (train, holdout; the plan does not change them): "
                     f"{sim[0]['replenishments']}, {sim[1]['replenishments']}")
    if max_moves is None:
        lines.append(f"Swap refinement passes: {plan.passes}")
    if plan.skipped:
        lines.append(f"Not placed (budget too small): {', '.join(plan.skipped)}")
    lines.append("Largest moves by train_lines:")
    lines += [f"  {i:<11}{fr or '(none)':>8} -> {to:<8} lines {n:>4}  {why}" for i, fr, to, n, why in top]
    text = "\n".join(lines)
    with open(paths["report.txt"], "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text + "\n")
    return {"plan": plan, "sim": sim, "checks": res, "data": data, "paths": paths, "top": top, "text": text}


def _extra_params(params, replen_cm):
    """Report lines for the optional settings. Empty when none is set."""
    out = []
    if params.level_cm:
        out.append("Level penalty (cm per pick): " + ", ".join(f"{k}:{v}" for k, v in sorted(params.level_cm.items())))
    if params.heavy_kg is not None:
        out.append(f"Heavy items: weight_kg >= {params.heavy_kg} sit on level {params.heavy_max_level} or lower")
    if replen_cm is not None:
        out.append(f"Replenishment cost: {replen_cm} cm per trip (item weight in SLT010)")
    return out


def _params(args):
    """Build Params from the CLI options. Bad values are input errors."""
    heavy = None
    if args.heavy_kg is not None:
        try:
            heavy = Decimal(args.heavy_kg)
        except InvalidOperation:
            heavy = None
        if heavy is None or not heavy.is_finite() or heavy <= 0:
            raise InputError(f"--heavy-kg '{args.heavy_kg}' must be a number above 0")
    if (heavy is None) != (args.heavy_max_level is None):
        raise InputError("--heavy-kg and --heavy-max-level go together")
    if args.heavy_max_level is not None and args.heavy_max_level < 1:
        raise InputError("--heavy-max-level must be 1 or more")
    levels = parse_level_cm(args.level_cm) if getattr(args, "level_cm", None) is not None else {}
    base = (args.pitch_cm, args.bay_cm, args.front_cm) if hasattr(args, "pitch_cm") else ()
    return Params(*base, level_cm=levels, heavy_kg=heavy, heavy_max_level=args.heavy_max_level)


def cmd_generate(args):
    sample.generate(args.out, args.seed, args.v2)
    print(f"Wrote layout.csv, items.csv, current_slots.csv, orders.csv, planted.json to {args.out}")
    return 0


def cmd_check(args):
    data = load(args.layout, args.items, args.slots, args.orders)
    res = run_checks(data, Fit(data, _params(args)))
    for f in res.findings:
        print(f)
    print(f"{len(res.errors)} error(s), {len(res.findings) - len(res.errors)} warning(s)")
    return 2 if res.errors else 0


def cmd_optimize(args):
    s = optimize(args.layout, args.items, args.slots, args.orders, args.out,
                 args.max_moves, args.train_share, _params(args), args.replen_cm, args.fixes_outside_budget)
    print(s["text"])
    print("Files written:\n" + "\n".join(f"  {p}" for p in s["paths"].values()))
    return 0


def _extended_demo(root):
    """Round 1 demo: levels, fit, quantity and replenishment, fixes outside the budget (synthetic v2 sample)."""
    src = os.path.join(root, "sample_v2")
    sample.generate(src, 3, v2=True)
    files = [os.path.join(src, n) for n in ("layout.csv", "items.csv", "current_slots.csv", "orders.csv")]
    params = Params(level_cm=parse_level_cm("1:0,2:0,3:150"), heavy_kg=Decimal("15"), heavy_max_level=2)
    print("\nExtended: v2 sample with 3 levels, cube, weight, quantity (--level-cm 1:0,2:0,3:150, "
          "--heavy-kg 15, --heavy-max-level 2)")
    runs = [("Full plan with levels and fit", dict()),
            ("Full plan with --replen-cm 2000", dict(replen_cm=2000)),
            ("Budget plan, --max-moves 5 --fixes-outside-budget", dict(max_moves=5, fixes_outside=True))]
    paths = []
    for name, kw in runs:
        r = optimize(*files, os.path.join(root, "v2_" + str(len(paths))), params=params, **kw)
        paths += list(r["paths"].values())
        print(f"\n{name}")
        for f in r["checks"].findings:
            if f.code == "SLT016":
                print(f"  {f}")
        print(table(r["sim"]))
        print(f"  Moves: {len(r['plan'].moves)}; replenishments train/holdout: "
              f"{r['sim'][0]['replenishments']}/{r['sim'][1]['replenishments']}")
        if r["plan"].fixes is not None:
            print(f"  fixes {r['plan'].fixes} (outside budget); improvement moves {r['plan'].improvements}")
    return [os.path.join(src, "planted.json")] + paths


def cmd_demo(args):
    t0 = time.perf_counter()
    root = args.out
    src = os.path.join(root, "sample")
    sample.generate(src, 3)
    files = [os.path.join(src, n) for n in ("layout.csv", "items.csv", "current_slots.csv", "orders.csv")]
    full = optimize(*files, os.path.join(root, "full"))
    data = full["data"]
    zones = {z: sum(1 for loc in data.layout.values() if loc.zone == z) for z in ("AMB", "COLD")}
    aisles = len({loc.aisle for loc in data.layout.values()})
    print(f"Layout: {len(data.layout)} locations in {aisles} aisles (AMB {zones['AMB']}, COLD {zones['COLD']}); "
          f"{len(data.items)} items; {len({r[0] for r in data.order_rows})} orders")
    print(f"Travel model: {TRAVEL_MODEL}")
    warnings = [f for f in full["checks"].findings if f.level == "WARNING"]
    print(f"SLT warnings: {len(warnings)}")
    for f in warnings:
        print(f"  {f}")
    print("\nFull plan (SLT010 + SLT011)")
    print(table(full["sim"]))
    print(f"  Moves: {len(full['plan'].moves)}")
    print("  5 largest moves by train_lines:")
    for i, fr, to, n, why in full["top"]:
        print(f"    {i:<11}{fr or '(none)':>8} -> {to:<8} lines {n:>4}  {why}")
    bud = optimize(*files, os.path.join(root, "budget"), max_moves=30)
    print("\nBudget plan (SLT012, --max-moves 30)")
    print(table(bud["sim"]))
    print(f"  Moved items: {len(bud['plan'].moves)}")
    extra = _extended_demo(root) if args.extended else []
    print("\nFiles written:")
    for p in files + [os.path.join(src, "planted.json")] + list(full["paths"].values()) + list(bud["paths"].values()) + extra:
        print(f"  {p}")
    print(f"Done in {time.perf_counter() - t0:.1f} s. All data is synthetic; the saving is not a real result.")
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="python -m slotting", description="Warehouse slotting optimizer (synthetic data).")
    sub = p.add_subparsers(dest="command", required=True)
    g = sub.add_parser("generate-sample", help="write a synthetic sample")
    g.add_argument("--out", required=True)
    g.add_argument("--seed", type=int, default=3)
    g.add_argument("--v2", action="store_true", help="add levels, cube, weight, quantity and slot_units")
    g.set_defaults(func=cmd_generate)
    for name, func in (("check", cmd_check), ("optimize", cmd_optimize)):
        c = sub.add_parser(name)
        for opt in ("--layout", "--items", "--slots", "--orders"):
            c.add_argument(opt, required=True)
        c.set_defaults(func=func)
        c.add_argument("--heavy-kg", help="items at or above this weight are heavy")
        c.add_argument("--heavy-max-level", type=int, help="heavy items sit on this level or lower")
        if name == "optimize":
            c.add_argument("--level-cm", help='extra cm per pick by level, for example "1:0,2:0,3:150"')
            c.add_argument("--replen-cm", type=int, help="walk-equivalent cm per replenishment trip")
            c.add_argument("--fixes-outside-budget", action="store_true",
                           help="with --max-moves: required fixes do not count against the budget")
            c.add_argument("--out", required=True)
            c.add_argument("--max-moves", type=int)
            c.add_argument("--train-share", type=float, default=0.7)
            c.add_argument("--pitch-cm", type=int, default=400)
            c.add_argument("--bay-cm", type=int, default=120)
            c.add_argument("--front-cm", type=int, default=300)
    d = sub.add_parser("demo", help="generate the sample, run a full plan and a 30-move plan")
    d.add_argument("--out", default="demo_out")
    d.add_argument("--extended", action="store_true", help="also run the v2 sample (levels, fit, quantity)")
    d.set_defaults(func=cmd_demo)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
