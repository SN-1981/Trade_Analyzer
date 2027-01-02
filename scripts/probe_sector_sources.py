"""P9 live check (read-only): which constituent CSVs answer, and does Bhavcopy state a trade date?

Run from the repo root:  python scripts/probe_sector_sources.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sector_map  # noqa: E402
from kite_mcp_server import query_nse_bhavcopy_quotes  # noqa: E402


def main() -> None:
    got, transient = sector_map.fetch_all(log=lambda _e, msg, **_k: print("  " + msg))
    print(f"CSV: {len(got)}/{len(sector_map.INDICES)} answered; retryable failures: {sorted(transient) or 'none'}")
    quotes = query_nse_bhavcopy_quotes(["RELIANCE", "M&M", "BAJAJ-AUTO"])
    if not quotes:
        print("BHAVCOPY: no quotes returned")
    for symbol, q in quotes.items():
        print(f"BHAVCOPY {symbol}: close={q['close']} prev_close={q['prev_close']} date={q['date']} fields={q['fields']}")


if __name__ == "__main__":
    main()
