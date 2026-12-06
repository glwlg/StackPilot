#!/usr/bin/python3
"""Translate the supported OpenClash service actions to the Debian control service."""

import json
import socket
import sys

ACTIONS = {
    "status": "status", "start": "start", "stop": "stop",
    "restart": "apply", "restart-service": "restart-service", "stream": "stream",
}
action = ACTIONS.get(sys.argv[1] if len(sys.argv) > 1 else "")
if not action or (action == "stream" and len(sys.argv) != 3):
    print("不支持此服务操作", file=sys.stderr)
    sys.exit(2)

try:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(1200)
        client.connect("/run/stackpilot-openclash/control.sock")
        request = {"action": action}
        if action == "stream":
            request["service"] = sys.argv[2]
        client.sendall((json.dumps(request) + "\n").encode())
        with client.makefile("r", encoding="utf-8") as reader:
            result = json.loads(reader.readline(65536))
    if result.get("message"):
        print(result["message"])
    sys.exit(0 if result.get("ok") else 1)
except (OSError, ValueError):
    print("无法连接 OpenClash 服务管理", file=sys.stderr)
    sys.exit(1)
