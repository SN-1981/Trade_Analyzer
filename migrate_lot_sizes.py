#!/usr/bin/env python3
"""
Correct lot sizes on ACTIVE options_legs using exchange_specs (TODO-V02), and report
legs whose expiry is not a real NSE contract date (TODO-V03).

DRY RUN by default: prints the plan and changes nothing.  Use --apply to write; a timestamped
backup of the database is copied next to it first.  Realized-trade history is only REPORTED,
never rewritten (recomputing historical P&L is a deliberate, separate decision).

    python migrate_lot_sizes.py --db portfolio.db            # dry run
    python migrate_lot_sizes.py --db portfolio.db --apply
"""
import argparse, shutil, sqlite3, sys
from datetime import datetime
from exchange_specs import lot_size, is_valid_expiry


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="portfolio.db")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()

    con = sqlite3.connect(a.db)
    con.row_factory = sqlite3.Row
    legs = con.execute(
        "SELECT rowid AS rid, name, underlying, expiry_date, lots, lot_size, lot_qty, status "
        "FROM options_legs WHERE status = 'ACTIVE'").fetchall()

    changes, warnings = [], []
    for l in legs:
        want = lot_size(l["underlying"], l["expiry_date"])
        if not is_valid_expiry(l["underlying"], l["expiry_date"]):
            warnings.append(f"  ! {l['name']}: expiry {l['expiry_date']} is not an NSE contract date for {l['underlying']}")
        if l["lot_size"] != want or l["lot_qty"] != (l["lots"] or 1) * want:
            changes.append((l, want, (l["lots"] or 1) * want))

    print(f"ACTIVE legs: {len(legs)} | lot-size corrections: {len(changes)} | expiry warnings: {len(warnings)}")
    for l, want, qty in changes:
        print(f"  {l['name']:<24} lot_size {l['lot_size']} -> {want}   lot_qty {l['lot_qty']} -> {qty}")
    for w in warnings:
        print(w)

    cols = {r[1] for r in con.execute("PRAGMA table_info(options_realized_trades)")}
    if {"underlying", "lot_qty"} <= cols:
        n = con.execute("SELECT COUNT(*) FROM options_realized_trades WHERE underlying LIKE 'NIFTY%' "
                        "AND lot_qty = 75").fetchone()[0]
        print(f"Realized NIFTY trades stored with qty 75 (REPORT ONLY, not modified): {n}")

    if not changes:
        return 0
    if not a.apply:
        print("\nDry run: nothing written. Re-run with --apply to update.")
        return 0

    bak = f"{a.db}.pre_lotfix_{datetime.now():%Y%m%d_%H%M%S}"
    shutil.copy2(a.db, bak)
    with con:
        for l, want, qty in changes:
            con.execute("UPDATE options_legs SET lot_size = ?, lot_qty = ? WHERE rowid = ?", (want, qty, l["rid"]))
    print(f"\nApplied. Backup: {bak}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
