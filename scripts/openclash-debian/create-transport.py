#!/usr/bin/env python3

import grp
import json
import os
import secrets
import sys
from pathlib import Path

state = Path(sys.argv[1])
proxy_group = sys.argv[2]
group_id = grp.getgrnam(sys.argv[3]).gr_gid
username = "sp_" + secrets.token_urlsafe(12)
password = secrets.token_urlsafe(32)
transport = state / "subscription-transport.json"
auth = state / "etc/openclash/.stackpilot-update-auth"
for path, content, mode in (
    (transport, json.dumps({"proxy": proxy_group, "username": username, "password": password}), 0o600),
    (auth, username + "\n" + password + "\n", 0o640),
):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, "w") as stream:
        stream.write(content)
    os.chown(path, 0, group_id)
