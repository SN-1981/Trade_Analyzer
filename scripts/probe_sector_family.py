"""P13 live check (read-only, writes no state): can this machine fetch and parse the sectoral index page?

Run from the repo root:  python scripts/probe_sector_family.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sector_family  # noqa: E402


def main() -> int:
    print(f"GET {sector_family.SOURCE_URL}")
    try:
        family = sector_family.parse_family(sector_family._http_get(sector_family.SOURCE_URL, 15.0))
    except Exception as exc:  # noqa: BLE001 - the point is to report the reason
        print(f"NOT USABLE: {type(exc).__name__}: {exc}")
        print("Keep SUTRANA_SECTOR_FAMILY_AUTOREFRESH=0.")
        return 1
    new, gone = sector_family.diff_tracked(family)
    print(f"OK: {len(family)} sectoral indices")
    print(f"Not tracked ({len(new)}): {', '.join(new) or 'none'}")
    print(f"Tracked but not listed: {', '.join(gone) or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
