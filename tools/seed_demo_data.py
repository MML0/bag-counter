"""Create the SIMULATED demo history (data/counts_demo.db). See app/demo.py.
Usage: python seed_demo_data.py <project_root> [--months 12] [--seed 7]"""
import argparse, sys
from pathlib import Path
ap = argparse.ArgumentParser(); ap.add_argument("root", type=Path); ap.add_argument("--months", type=int, default=12); ap.add_argument("--seed", type=int, default=7)
a = ap.parse_args(); sys.path.insert(0, str(a.root / "app"))
import demo  # noqa: E402
n, rows, ev = demo.build(a.root / "data/counts_demo.db", a.months, a.seed)
print(f"wrote data/counts_demo.db: {n:,} bags, {rows:,} per-bag rows, {ev} events")
