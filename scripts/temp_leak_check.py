"""Gate stage: the test runs left nothing behind in the temp folder they were given.

``verify-before-ship.ps1`` points ``TEMP``/``TMP`` at a folder of its own for the two pytest
stages, then runs this on it. Anything still there is a test (or a child process of one) that
made a folder or file and did not remove it, which piles up in the system temp folder across runs.

Exit codes: 0 clean, 1 leftovers (named), 3 NOT CONFIRMED (the folder is not there to read).
The tools' own per-user caches are not the tests' leaks and are ignored (`TOOL_CACHES`); the gate
removes the whole folder afterwards, so they do not pile up either.
"""

from __future__ import annotations

import fnmatch
import sys
from pathlib import Path

# A cache the tool itself keeps in the temp folder between runs: pytest's `pytest-of-<user>` run
# folders, node's compile cache, semgrep's tool folder.
TOOL_CACHES = ("pytest-of-*", "node-compile-cache", "semgrep-mcp")

EXIT_CLEAN, EXIT_LEFTOVERS, EXIT_NOT_CONFIRMED = 0, 1, 3


def leftovers(root: Path) -> list[str]:
    """Names directly under ``root`` that are not a tool's own cache, sorted."""
    return sorted(
        entry.name for entry in root.iterdir()
        if not any(fnmatch.fnmatch(entry.name, pattern) for pattern in TOOL_CACHES)
    )


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: temp_leak_check.py <temp folder the tests ran in>", file=sys.stderr)
        return EXIT_NOT_CONFIRMED
    root = Path(argv[1])
    if not root.is_dir():
        print(f"NOT CONFIRMED: {root} is not a folder, so nothing could be read from it")
        return EXIT_NOT_CONFIRMED
    left = leftovers(root)
    if left:
        print(f"{len(left)} test-made entries left in the temp folder:")
        for name in left:
            print(f"  {name}")
        print("Remove them where the test makes them (pytest's tmp_path, or tests/fixtures/scratch.py).")
        return EXIT_LEFTOVERS
    print("the temp folder is clean: the tests removed everything they made")
    return EXIT_CLEAN


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
