#!/usr/bin/env python3
"""A frame source for gen's camera, speaking gen-camera/1.

gen asks for frames over a line link (gen's docs/camera.md defines the
protocol); this program answers with pictures from one of these inputs:

    testcard                 colour bars and a capture counter (no tools needed)
    image:PATH               a still picture, any format ffmpeg reads
    mac[:N]                  a Mac's camera N (AVFoundation, default 0) through ffmpeg
    v4l2[:/dev/videoN]       a Linux camera through ffmpeg

and reaches gen in one of two ways:

    --listen PATH            a Unix socket; QEMU connects to it
                             (gen: tools/qemu.py --camera PATH)
    --connect tcp:HOST:PORT  a TCP port, such as the one adb forwards to the
                             phone: adb forward tcp:7002 localabstract:gen-camera
                             Reconnects when gen restarts.

Examples:

    gen_camera_source.py --listen /tmp/camera.sock testcard
    gen_camera_source.py --connect tcp:127.0.0.1:7002 mac:0
    gen_camera_source.py --listen /tmp/camera.sock image:photo.jpg --camera front

Every frame is scaled to fit inside the size gen asks for, keeping its
shape, and sent as 8-bit RGB. Nothing is stored; a camera is opened for
one frame and closed again.
"""

import argparse
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import time

PROTOCOL = "gen-camera/1"
MAX_WIDTH, MAX_HEIGHT = 640, 480


# ------------------------------------------------------------------ inputs

BARS = [(235, 235, 235), (235, 235, 16), (16, 235, 235), (16, 235, 16),
        (235, 16, 235), (235, 16, 16), (16, 16, 235), (16, 16, 16)]


def fit(width, height, max_w, max_h):
    """The largest size of this shape inside max_w x max_h (at least 1 x 1)."""
    if height * max_w // width <= max_h:
        w, h = max_w, height * max_w // width
    else:
        w, h = width * max_h // height, max_h
    return max(1, min(w, max_w)), max(1, min(h, max_h))


class TestCard:
    """Colour bars over a grey ramp, with the capture count as white blocks."""

    name = "Test card"

    def __init__(self):
        self.count = 0

    def capture(self, max_w, max_h):
        w, h = fit(4, 3, max_w, max_h)
        self.count += 1
        rows = []
        bars_h = h * 2 // 3
        bar_row = b"".join(bytes(BARS[x * len(BARS) // w]) for x in range(w))
        ramp_row = b"".join(bytes((v, v, v)) for v in (x * 255 // max(1, w - 1) for x in range(w)))
        rows = [bytearray(bar_row) for _ in range(bars_h)] + [bytearray(ramp_row) for _ in range(h - bars_h)]
        block = max(2, w // 40)
        for i in range(min(self.count, 10)):
            for y in range(block, min(2 * block, h)):
                for x in range(block * (2 * i + 1), min(block * (2 * i + 2), w)):
                    rows[y][3 * x:3 * x + 3] = b"\xff\xff\xff"
        return w, h, b"".join(rows)


class Ffmpeg:
    """One frame from whatever ffmpeg can open, scaled and converted by ffmpeg."""

    def __init__(self, name, input_args):
        if not shutil.which("ffmpeg"):
            sys.exit("this input needs ffmpeg (brew install ffmpeg / apt install ffmpeg)")
        self.name = name
        self.input_args = input_args

    def capture(self, max_w, max_h):
        # ffmpeg fits the frame in the box keeping its shape, and writes a
        # binary PPM, whose header carries the size it chose.
        scale = f"scale=w={max_w}:h={max_h}:force_original_aspect_ratio=decrease"
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", *self.input_args,
               "-frames:v", "1", "-vf", scale, "-f", "image2pipe", "-vcodec", "ppm", "-"]
        out = subprocess.run(cmd, capture_output=True, timeout=12)
        if out.returncode != 0 or not out.stdout:
            lines = out.stderr.decode(errors="replace").strip().splitlines()
            raise RuntimeError(lines[-1] if lines else "ffmpeg gave no frame")
        return read_ppm(out.stdout)


def read_ppm(data):
    """Width, height and RGB bytes of a binary 8-bit PPM (P6)."""
    fields, at = [], 0
    while len(fields) < 4:
        while data[at:at + 1].isspace():
            at += 1
        if data[at:at + 1] == b"#":
            at = data.index(b"\n", at) + 1
            continue
        end = at
        while not data[end:end + 1].isspace():
            end += 1
        fields.append(data[at:end])
        at = end
    if fields[0] != b"P6" or fields[3] != b"255":
        raise RuntimeError("ffmpeg gave a frame that is not 8-bit RGB")
    w, h = int(fields[1]), int(fields[2])
    pixels = data[at + 1:at + 1 + w * h * 3]
    if len(pixels) != w * h * 3:
        raise RuntimeError("ffmpeg gave a short frame")
    return w, h, pixels


def ffmpeg_input(spec):
    kind, _, arg = spec.partition(":")
    if kind == "image":
        if not os.path.exists(arg):
            sys.exit(f"no such file: {arg}")
        return Ffmpeg(os.path.basename(arg), ["-i", arg])
    if kind == "mac":
        # AVFoundation needs a frame rate the camera supports; 30 is common.
        return Ffmpeg(f"Mac camera {arg or '0'}", ["-f", "avfoundation", "-framerate", "30",
                                                   "-i", f"{arg or '0'}:none"])
    if kind == "v4l2":
        return Ffmpeg(arg or "/dev/video0", ["-f", "v4l2", "-i", arg or "/dev/video0"])
    sys.exit(f"unknown input {spec!r}: testcard, image:PATH, mac[:N] or v4l2[:DEVICE]")


# ------------------------------------------------------------------ protocol

class Source:
    def __init__(self, inputs):
        # inputs: [(camera id, facing, input)]
        self.inputs = inputs

    def hello(self):
        return {"type": "hello", "protocol": PROTOCOL, "source": "gen-camera",
                "cameras": [{"id": cid, "facing": facing, "name": inp.name} for cid, facing, inp in self.inputs]}

    def reply(self, request):
        kind = request.get("type")
        base = {"id": request.get("id")}
        if kind == "hello":
            if request.get("protocol") != PROTOCOL:
                return {**base, "type": "error", "error": f"this source speaks {PROTOCOL} only"}
            return {**base, **self.hello()}
        if kind == "capture":
            cid = request.get("camera")
            found = [inp for c, _, inp in self.inputs if c == cid]
            if not found:
                return {**base, "type": "error", "error": f"no camera {cid!r}"}
            try:
                max_w = int(request.get("maxWidth", MAX_WIDTH))
                max_h = int(request.get("maxHeight", MAX_HEIGHT))
            except (TypeError, ValueError):
                return {**base, "type": "error", "error": "maxWidth and maxHeight must be integers"}
            if max_w < 1 or max_h < 1:
                return {**base, "type": "error", "error": "maxWidth and maxHeight must be positive"}
            max_w, max_h = min(max_w, MAX_WIDTH), min(max_h, MAX_HEIGHT)
            try:
                w, h, data = found[0].capture(max_w, max_h)
            except (RuntimeError, subprocess.TimeoutExpired) as e:
                return {**base, "type": "error", "error": f"the camera failed: {e}"}
            assert len(data) == w * h * 3 and w <= max_w and h <= max_h
            return {**base, "type": "frame", "camera": cid, "width": w, "height": h,
                    "format": "rgb888", "data": base64.b64encode(data).decode()}
        return {**base, "type": "error", "error": f"unknown request type {kind!r}"}

    def serve(self, conn, log):
        """Answer requests until the link closes; returns how many."""
        served = 0
        buf = b""
        with conn:
            while True:
                try:
                    chunk = conn.recv(65536)
                except OSError:
                    return served
                if not chunk:
                    return served
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    try:
                        request = json.loads(line)
                    except ValueError:
                        continue  # a terminal's noise, or an echo
                    if not isinstance(request, dict) or "type" not in request or request.get("type") == "frame":
                        continue
                    reply = self.reply(request)
                    served += 1
                    log(f"{request.get('type')} -> {reply['type']}"
                        + (f" {reply['width']}x{reply['height']}" if reply["type"] == "frame" else ""))
                    conn.sendall(json.dumps(reply).encode() + b"\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument("--listen", metavar="PATH", help="Unix socket for QEMU to connect to")
    where.add_argument("--connect", metavar="tcp:HOST:PORT", help="connect to gen, e.g. through adb forward")
    ap.add_argument("--camera", default="back", help="the camera's id (default back)")
    ap.add_argument("--facing", choices=["back", "front", "external"],
                    help="which way it faces (default: back for testcard and images, front for mac)")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("input", help="testcard, image:PATH, mac[:N] or v4l2[:DEVICE]")
    args = ap.parse_args(argv)

    inp = TestCard() if args.input == "testcard" else ffmpeg_input(args.input)
    facing = args.facing or ("front" if args.input.startswith("mac") else "back")
    source = Source([(args.camera, facing, inp)])

    def log(text):
        if not args.quiet:
            print(f"gen-camera: {text}", file=sys.stderr, flush=True)

    if args.listen:
        if os.path.exists(args.listen):
            os.unlink(args.listen)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(args.listen)
        srv.listen(1)
        log(f"listening on {args.listen} ({inp.name})")
        while True:
            conn, _ = srv.accept()
            log("gen connected")
            source.serve(conn, log)
            log("gen went away")
    else:
        kind, _, rest = args.connect.partition(":")
        host, _, port = rest.rpartition(":")
        if kind != "tcp" or not host or not port.isdigit():
            ap.error("--connect takes tcp:HOST:PORT")
        log(f"connecting to {args.connect} ({inp.name})")
        while True:
            try:
                conn = socket.create_connection((host, int(port)), timeout=5)
                conn.settimeout(None)
            except OSError:
                time.sleep(2)
                continue
            # adb accepts a forwarded connection even with no phone behind
            # it; say so only once something was answered.
            if source.serve(conn, log):
                log("gen went away; reconnecting")
            time.sleep(2)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
