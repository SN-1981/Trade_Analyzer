"""Static undefined-name gate (stdlib-only F821-class detector), 2026-12-21.

Single source of truth for the zero-undefined-names gate:
  * tests/test_sutrana.py::test_108_no_undefined_names imports scan_repo(),
  * `python check_undefined_names.py` runs the same scan as a <1s preflight
    before a daemon restart (the full pytest suite is ~6 minutes).

Why this exists: three production incidents (ac65bf6, f9f88bb) crashed live
intervals with NameError only AFTER the daemon ran — the bugs sat in
mdr_phases/ seam files that (a) unit tests never executed with live-shaped
data (e.g. zero ACTIVE option legs) and (b) the old test_108 gate never
scanned, because it globbed repo-root *.py only. symtable is stdlib (pyflakes
is not installed here), models real lexical scoping — a name imported inside
one function is NOT visible to its siblings — which is exactly the failure
mode the daemon kept hitting.
"""
import builtins
import pathlib
import symtable
import sys
from typing import List

_IMPLICIT = set(dir(builtins)) | {
    "__file__", "__name__", "__doc__", "__package__", "__loader__",
    "__spec__", "__builtins__", "__cached__", "__annotations__", "__path__",
}

# Production import surface of the daemon: repo-root modules + the SA-34 seam
# package. tests/ are executed by pytest itself; scratch/, .kilo/ and backups/
# hold old working copies that are intentionally not runtime code.
SCAN_GLOBS = ("*.py", "mdr_phases/*.py")


def undefined_names(src: str, filename: str) -> List[str]:
    """Return human-readable findings for names referenced but never bound in
    any enclosing lexical scope, the module's globals, or builtins."""
    top = symtable.symtable(src, filename, "exec")
    findings: List[str] = []

    def walk(table, inherited):
        bound_here = {
            s.get_name()
            for s in table.get_symbols()
            if s.is_assigned() or s.is_imported() or s.is_namespace() or s.is_parameter()
        }
        available = inherited | bound_here
        for s in table.get_symbols():
            name = s.get_name()
            if (
                s.is_referenced()
                and not s.is_assigned()
                and not s.is_imported()
                and not s.is_namespace()
                and not s.is_parameter()
                and not s.is_free()
                and name not in available
                and name not in _IMPLICIT
            ):
                findings.append(f"{filename}: undefined name {name!r}")
        for child in table.get_children():
            walk(child, available)

    walk(top, set())
    return findings


def scan_repo(repo_dir) -> List[str]:
    """Scan the daemon's production import surface (SCAN_GLOBS) for undefined names."""
    findings: List[str] = []
    for pattern in SCAN_GLOBS:
        for py_file in sorted(pathlib.Path(repo_dir).glob(pattern)):
            findings.extend(undefined_names(py_file.read_text(encoding="utf-8"), py_file.name))
    return findings


def main() -> int:
    repo_dir = pathlib.Path(__file__).resolve().parent
    findings = scan_repo(repo_dir)
    if findings:
        print(f"FAIL: {len(findings)} undefined-name finding(s):", file=sys.stderr)
        for finding in findings:
            print(f"  - {finding}", file=sys.stderr)
        return 1
    print("OK: no undefined names across repo-root modules and mdr_phases/ seams.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
