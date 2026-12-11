"""Fail if a tracked file looks like it holds a credential."""

import re
import subprocess
import sys
from pathlib import Path

PATTERNS = {
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "GitHub token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    "AWS access key": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "URL with password": re.compile(r"\b[a-z+]+://[^/\s:@'\"{}$]+:[^/\s@'\"{}$]{6,}@"),
}


def main() -> int:
    tracked = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard"],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    found = []
    for name in tracked:
        path = Path(name)
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        found += [f"{name}: {label}" for label, rx in PATTERNS.items() if rx.search(text)]
    print("\n".join(found) or f"no credential patterns in {len(tracked)} files")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
