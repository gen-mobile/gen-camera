#!/usr/bin/env python3
"""Check that a frame source speaks gen-camera/1 the way gen expects.

gen's side of the protocol is defined in gen's docs/camera.md and
implemented in kernel/src/camera.rs. This plays gen: it connects to a
source and checks every answer against the rules gen applies, plus the
ones gen relies on without checking (ids echoed, errors for bad requests).

    camera_check.py unix:/tmp/camera.sock
    camera_check.py tcp:127.0.0.1:7002      (a source that listens on TCP)

Exit status 0 if every check passed.
"""

import base64
import binascii
import json
import socket
import sys

PROTOCOL = "gen-camera/1"
FACINGS = {"back", "front", "external"}
MAX_WIDTH, MAX_HEIGHT = 640, 480
TIMEOUT = 15  # gen's capture deadline


class Link:
    def __init__(self, address):
        kind, _, rest = address.partition(":")
        if kind == "unix":
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.connect(rest)
        elif kind == "tcp":
            host, _, port = rest.rpartition(":")
            self.sock = socket.create_connection((host, int(port)))
        else:
            sys.exit(f"address must be unix:PATH or tcp:HOST:PORT, not {address!r}")
        self.sock.settimeout(TIMEOUT)
        self.buf = b""
        self.next_id = 100

    def send_raw(self, line):
        self.sock.sendall(line + b"\n")

    def request(self, message):
        self.next_id += 1
        message = {**message, "id": self.next_id}
        self.send_raw(json.dumps(message).encode())
        while b"\n" not in self.buf:
            chunk = self.sock.recv(1 << 20)
            if not chunk:
                raise ConnectionError("the source closed the link")
            self.buf += chunk
        line, self.buf = self.buf.split(b"\n", 1)
        return self.next_id, json.loads(line)


def main(argv):
    if len(argv) != 2:
        sys.exit(__doc__)
    link = Link(argv[1])
    failures = []

    def check(name, ok, detail=""):
        print(f"{'ok  ' if ok else 'FAIL'} {name}" + (f": {detail}" if detail and not ok else ""))
        if not ok:
            failures.append(name)
        return ok

    rid, hello = link.request({"type": "hello", "protocol": PROTOCOL})
    check("hello is answered with hello", hello.get("type") == "hello", json.dumps(hello)[:200])
    check("hello echoes the id", hello.get("id") == rid)
    check("hello names the protocol", hello.get("protocol") == PROTOCOL)
    cameras = hello.get("cameras")
    check("hello lists at least one camera", isinstance(cameras, list) and len(cameras) > 0)
    cameras = cameras if isinstance(cameras, list) else []
    ids = [c.get("id") for c in cameras if isinstance(c, dict)]
    check("every camera has a string id", len(ids) == len(cameras) and all(isinstance(i, str) and i for i in ids))
    check("camera ids are unique", len(set(ids)) == len(ids))
    check("every facing is back, front or external",
          all(c.get("facing", "external") in FACINGS for c in cameras if isinstance(c, dict)))

    rid, other = link.request({"type": "hello", "protocol": "gen-camera/0"})
    check("another protocol's hello is an error", other.get("type") == "error" and other.get("id") == rid)

    for cid in ids:
        for max_w, max_h in [(64, 48), (640, 480), (1, 1), (33, 7), (5000, 5000)]:
            name = f"capture {cid} within {max_w}x{max_h}"
            rid, frame = link.request({"type": "capture", "camera": cid, "maxWidth": max_w, "maxHeight": max_h})
            if not check(f"{name}: a frame", frame.get("type") == "frame", json.dumps(frame)[:200]):
                continue
            w, h = frame.get("width"), frame.get("height")
            box_w, box_h = min(max_w, MAX_WIDTH), min(max_h, MAX_HEIGHT)
            check(f"{name}: id and camera echoed", frame.get("id") == rid and frame.get("camera") == cid)
            check(f"{name}: format rgb888", frame.get("format") == "rgb888")
            sized = isinstance(w, int) and isinstance(h, int) and 1 <= w <= box_w and 1 <= h <= box_h
            check(f"{name}: size inside the box gen accepts", sized, f"{w}x{h}")
            try:
                data = base64.b64decode(frame.get("data", ""), validate=True)
            except (binascii.Error, ValueError, TypeError):
                check(f"{name}: data is base64", False)
                continue
            if sized:
                check(f"{name}: data is width*height*3 bytes", len(data) == w * h * 3, f"{len(data)} bytes")

    for name, request in [
        ("a camera that does not exist", {"type": "capture", "camera": "\u0000none", "maxWidth": 8, "maxHeight": 8}),
        ("a zero size", {"type": "capture", "camera": ids[0] if ids else "back", "maxWidth": 0, "maxHeight": 8}),
        ("an unknown request", {"type": "zoom"}),
    ]:
        rid, reply = link.request(request)
        check(f"{name} is an error", reply.get("type") == "error" and reply.get("id") == rid
              and isinstance(reply.get("error"), str), json.dumps(reply)[:200])

    link.send_raw(b"this is not json")
    rid, reply = link.request({"type": "hello", "protocol": PROTOCOL})
    check("a line that is not JSON is ignored", reply.get("type") == "hello" and reply.get("id") == rid)

    print(f"{'all ok' if not failures else f'{len(failures)} failed'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
