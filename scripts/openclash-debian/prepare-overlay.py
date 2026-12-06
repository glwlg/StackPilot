#!/usr/bin/env python3
"""Convert this machine's existing Debian overwrite into an input/output based script."""

import argparse
import os
from pathlib import Path
import re


def prepare(source: Path, output: Path, old_name: str, new_name: str) -> None:
    text = source.read_text()
    text, raw_count = re.subn(
        r"raw_path\s*=\s*'/etc/mihomo/raw/[^']+\.yaml'",
        "raw_path = os.environ['STACKPILOT_OC_SOURCE']",
        text,
    )
    if raw_count != 1:
        raise RuntimeError("Expected exactly one raw_path assignment in the existing Debian overwrite")
    substitutions = {
        "out_path = '/etc/mihomo/config.yaml.tmp'": "out_path = os.environ['STACKPILOT_OC_OUTPUT']",
        old_name: new_name,
    }
    for old, new in substitutions.items():
        if text.count(old) != 1:
            raise RuntimeError(f"Expected exactly one occurrence of {old!r} in the existing Debian overwrite")
        text = text.replace(old, new)
    fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        stream.write(text)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--old-name", required=True)
    parser.add_argument("--new-name", required=True)
    args = parser.parse_args()
    prepare(args.source, args.output, args.old_name, args.new_name)


if __name__ == "__main__":
    main()
