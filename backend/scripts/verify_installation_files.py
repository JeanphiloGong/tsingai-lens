"""Inventory an offline Lens directory or compare a restore with its inventory.

Use a protected manifest outside the tree. It contains relative paths, modes,
lengths and SHA-256 digests. No application settings or databases are opened.
"""

from __future__ import annotations

import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import stat
import sys


FORMAT = "lens-installation-files.v1"


def inventory(root: Path) -> dict:
    entries = {}

    def visit(path: Path):
        before = path.lstat()
        key = path.relative_to(root).as_posix()
        entry = {"mode": stat.S_IMODE(before.st_mode)}
        if stat.S_ISDIR(before.st_mode):
            entry["kind"] = "directory"
            for child in sorted(path.iterdir()):
                visit(child)
        elif stat.S_ISREG(before.st_mode):
            if before.st_nlink != 1:
                raise ValueError("Review hard-linked files separately")
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
                opened = os.fstat(stream.fileno())
                if not os.path.samestat(before, opened):
                    raise ValueError("File changed before reading")
                entry.update(kind="file", size=before.st_size, sha256=file_digest(stream, "sha256").hexdigest())
        else:
            raise ValueError("Review symlinks and special files separately")
        after = path.lstat()
        if (not os.path.samestat(before, after) or before.st_ctime_ns != after.st_ctime_ns
                or before.st_mtime_ns != after.st_mtime_ns or before.st_size != after.st_size):
            raise ValueError("Directory changed during inspection")
        entries[key] = entry

    if root.is_symlink() or not root.is_dir():
        raise ValueError("A directory is required")
    visit(root)
    return {"format": FORMAT, "entries": entries}


def compare(expected: dict, actual: dict) -> dict:
    if expected.get("format") != FORMAT or "." not in expected.get("entries", {}):
        raise ValueError("Invalid installation manifest")
    old, new = expected["entries"], actual["entries"]
    return {
        "missing": sorted(old.keys() - new.keys()),
        "extra": sorted(new.keys() - old.keys()),
        "changed": sorted(key for key in old.keys() & new.keys() if old[key] != new[key]),
    }


def write_report(path: Path, content: dict) -> None:
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
        json.dump(content, stream, sort_keys=True, separators=(",", ":"))
        stream.write("\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--compare", type=Path, help="Existing protected inventory of this tree")
    parser.add_argument("--report", type=Path, help="New manifest or difference report outside the directory")
    args = parser.parse_args()
    if args.report is None and (args.compare or sys.stdout.isatty()):
        parser.error("Use --report or redirect the inventory to a protected file")
    if args.report and args.report.resolve().is_relative_to(args.directory.resolve()):
        parser.error("Store the report outside the installation")
    try:
        actual = inventory(args.directory)
        if args.compare:
            expected = json.loads(args.compare.read_text(encoding="utf-8"))
            diff = compare(expected, actual)
            write_report(args.report, diff)
            print(json.dumps({name: len(keys) for name, keys in diff.items()}))
            return 2 if any(diff.values()) else 0
        if args.report:
            write_report(args.report, actual)
        else:
            json.dump(actual, sys.stdout, sort_keys=True, separators=(",", ":"))
            print()
        return 0
    except FileExistsError:
        print("Report already exists", file=sys.stderr)
    except (OSError, ValueError, TypeError, AttributeError):
        print("Cannot verify a stable, readable directory and manifest", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
