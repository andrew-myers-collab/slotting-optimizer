"""Command line: generate-sample, check, optimize, demo."""
import argparse
import csv
import os
import sys
import time

from . import sample
from .core import InputError, Params, group_orders, load, run_checks, split_orders
from .optimize import budget_plan, full_plan
from .simulate import SIM_COLUMNS, simulate_set, table

TRAVEL_MODEL = ("return routing from the dock (0,0) along the front cross aisle: "
                "distance = 2*X + 2*sum(deepest y per visited aisle)")


def _write(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)


def optimize(layout, items, slots, orders, out, max_moves=None, share=0.7, params=Params()):
    """Run checks, plan, simulate, and write the four output files. Return a summary dict."""
    data = load(layout, items, slots, orders)
    res = run_checks(data)
    if res.errors:
        raise InputError("checks failed:\n" + "\n".join(str(f) for f in res.errors))
    grouped = group_orders(data.order_rows, data.items)
    train_ids, hold_ids = split_orders(grouped, share)
    train = [grouped[k][1] for k in train_ids]
    hold = [grouped[k][1] for k in hold_ids]
    if max_moves is None:
        plan = full_plan(data.layout, data.items, res.slots, train, params)
        title = "Full plan (SLT010 turnover + SLT011 swap refinement)"
    else:
        plan = budget_plan(data.layout, data.items, res.slots, train, params, max_moves)
        title = f"Budget plan (SLT012, --max-moves {max_moves})"
    sim = [simulate_set(name, o, res.slots, plan.slots, data.layout, params)
           for name, o in (("train", train), ("holdout", hold))]

    os.makedirs(out, exist_ok=True)
    paths = {name: os.path.join(out, name) for name in
             ("proposed_slots.csv", "moves.csv", "simulation.csv", "report.txt")}
    _write(paths["proposed_slots.csv"], ["item", "location_id"], sorted(plan.slots.items()))
    _write(paths["moves.csv"], ["item", "from_location", "to_location", "train_lines", "reason"], plan.moves)
    _write(paths["simulation.csv"], SIM_COLUMNS, [[r[c] for c in SIM_COLUMNS] for r in sim])

    top = sorted(plan.moves, key=lambda m: (-m[3], m[0]))[:5]
    lines = [title,
             f"Parameters: pitch {params.pitch} cm, bay {params.bay} cm, front {params.front} cm, "
             f"train share {share}",
             f"Travel model: {TRAVEL_MODEL}",
             "Checks:"] + [f"  {f}" for f in res.findings] + [
             "Simulation (holdout orders were not used by the optimizer):", table(sim),
             f"Moved items: {len(plan.moves)}"]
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


def cmd_generate(args):
    sample.generate(args.out, args.seed)
    print(f"Wrote layout.csv, items.csv, current_slots.csv, orders.csv, planted.json to {args.out}")
    return 0


def cmd_check(args):
    res = run_checks(load(args.layout, args.items, args.slots, args.orders))
    for f in res.findings:
        print(f)
    print(f"{len(res.errors)} error(s), {len(res.findings) - len(res.errors)} warning(s)")
    return 2 if res.errors else 0


def cmd_optimize(args):
    params = Params(args.pitch_cm, args.bay_cm, args.front_cm)
    s = optimize(args.layout, args.items, args.slots, args.orders, args.out,
                 args.max_moves, args.train_share, params)
    print(s["text"])
    print("Files written:\n" + "\n".join(f"  {p}" for p in s["paths"].values()))
    return 0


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
    print("\nFiles written:")
    for p in files + [os.path.join(src, "planted.json")] + list(full["paths"].values()) + list(bud["paths"].values()):
        print(f"  {p}")
    print(f"Done in {time.perf_counter() - t0:.1f} s. All data is synthetic; the saving is not a real result.")
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="python -m slotting", description="Warehouse slotting optimizer (synthetic data).")
    sub = p.add_subparsers(dest="command", required=True)
    g = sub.add_parser("generate-sample", help="write a synthetic sample")
    g.add_argument("--out", required=True)
    g.add_argument("--seed", type=int, default=3)
    g.set_defaults(func=cmd_generate)
    for name, func in (("check", cmd_check), ("optimize", cmd_optimize)):
        c = sub.add_parser(name)
        for opt in ("--layout", "--items", "--slots", "--orders"):
            c.add_argument(opt, required=True)
        c.set_defaults(func=func)
        if name == "optimize":
            c.add_argument("--out", required=True)
            c.add_argument("--max-moves", type=int)
            c.add_argument("--train-share", type=float, default=0.7)
            c.add_argument("--pitch-cm", type=int, default=400)
            c.add_argument("--bay-cm", type=int, default=120)
            c.add_argument("--front-cm", type=int, default=300)
    d = sub.add_parser("demo", help="generate the sample, run a full plan and a 30-move plan")
    d.add_argument("--out", default="demo_out")
    d.set_defaults(func=cmd_demo)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
