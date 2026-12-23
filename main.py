#!/usr/bin/env python3
"""
Sandbox entrypoint: copy PREDICTED.json to /output/PREDICTED.json.

Prefers /bot/PREDICTED.json if it exists, otherwise uses PREDICTED.json
adjacent to this script. Creates /output directory if needed.
"""

import json
import sys
from pathlib import Path


def find_source_json() -> Path | None:
    """Return the path to the source PREDICTED.json, or None if not found."""
    bot_path = Path("/bot/PREDICTED.json")
    if bot_path.exists():
        return bot_path

    local_path = Path(__file__).with_name("PREDICTED.json")
    if local_path.exists():
        return local_path

    return None


def ensure_output_dir() -> Path:
    """Create /output directory if it doesn't exist and return it."""
    output_dir = Path("/output")
    output_dir.mkdir(parents=True, exist_ok=True)
    return output_dir


def copy_json(source: Path, dest: Path) -> None:
    """Copy source JSON file to destination, validating and preserving content."""
    content = source.read_text()
    try:
        json.loads(content)
    except json.JSONDecodeError as e:
        raise ValueError(f"Source file {source} contains invalid JSON: {e}") from e
    dest.write_text(content)


def verify_required_keys(path: Path) -> None:
    """Verify JSON file contains required keys: handle, order, receipt."""
    with path.open() as f:
        data = json.load(f)
    required = {"handle", "order", "receipt"}
    missing = required - set(data.keys())
    if missing:
        raise ValueError(f"Missing required keys in {path}: {sorted(missing)}")


def main() -> int:
    source = find_source_json()
    if source is None:
        print("ERROR: PREDICTED.json not found in /bot/ or beside main.py", file=sys.stderr)
        return 1

    output_dir = ensure_output_dir()
    dest = output_dir / "PREDICTED.json"

    copy_json(source, dest)
    print(f"Copied {source} -> {dest}")
    verify_required_keys(dest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
