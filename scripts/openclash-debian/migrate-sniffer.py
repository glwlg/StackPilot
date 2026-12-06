#!/usr/bin/env python3
"""Preserve the running Debian sniffer configuration in OpenClash's custom settings."""

import os
import shutil
import sys
from pathlib import Path

import yaml

current = Path(sys.argv[1])
destination = Path(sys.argv[2])
config = yaml.safe_load(current.read_text())
sniffer = config.get("sniffer") if isinstance(config, dict) else None
if not isinstance(sniffer, dict) or not sniffer.get("enable"):
    raise RuntimeError("Running Mihomo configuration does not have an enabled sniffer")
if destination.is_symlink():
    raise RuntimeError("Custom sniffer file must not be a symbolic link")
backup = destination.with_name(destination.name + ".openwrt-imported")
if backup.exists():
    raise RuntimeError("Imported custom sniffer backup already exists")
if destination.exists():
    shutil.copy2(destination, backup)
fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
with os.fdopen(fd, "w") as stream:
    yaml.safe_dump({"sniffer": sniffer}, stream, allow_unicode=True, sort_keys=False)
