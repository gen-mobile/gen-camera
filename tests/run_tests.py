#!/usr/bin/env python3
"""Tests for gen-camera.

1. tools/camera_check.py against the source with each input this machine
   has: the test card always, a generated image if ffmpeg is installed.
2. With --gen PATH (a checkout of github.com/chigichan24/gen, kernel
   built): boot gen on QEMU with this source on its camera link, type
   "写真を撮って" to the fake model, allow the camera on gen's prompt, and
   check that the photo is on screen.

    tests/run_tests.py [--gen ../gen]
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = os.path.join(ROOT, "source", "gen_camera_source.py")
CHECK = os.path.join(ROOT, "tools", "camera_check.py")


def start_source(sock, *args):
    proc = subprocess.Popen([sys.executable, SOURCE, "--quiet", "--listen", sock, *args])
    for _ in range(50):
        if os.path.exists(sock):
            return proc
        time.sleep(0.1)
    proc.kill()
    raise RuntimeError("the source did not start")


def make_image(path):
    """A 400 x 300 picture: left half red, right half green."""
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "color=c=0xdc1e28:s=200x300",
                    "-f", "lavfi", "-i", "color=c=0x14c83c:s=200x300",
                    "-filter_complex", "hstack", "-frames:v", "1", path], check=True)


def protocol(tmp):
    results = []
    inputs = [("testcard", "testcard")]
    if shutil.which("ffmpeg"):
        image = os.path.join(tmp, "picture.png")
        make_image(image)
        inputs.append(("image", f"image:{image}"))
    else:
        print("skip image input: ffmpeg is not installed")
    for name, spec in inputs:
        sock = os.path.join(tmp, f"{name}.sock")
        proc = start_source(sock, spec)
        try:
            print(f"== camera_check, {name}")
            results.append(subprocess.run([sys.executable, CHECK, f"unix:{sock}"]).returncode == 0)
        finally:
            proc.kill()
    return all(results)


def end_to_end(gen, tmp):
    """gen on QEMU takes a photo from this source and shows it."""
    if not shutil.which("ffmpeg"):
        print("skip end to end: needs ffmpeg for the picture")
        return True
    sys.path.insert(0, os.path.join(gen, "tools"))
    image = os.path.join(tmp, "picture.png")
    make_image(image)
    sock = os.path.join(tmp, "gen.sock")
    proc = start_source(sock, f"image:{image}")
    shot = os.path.join(tmp, "screen.png")
    try:
        print("== gen on QEMU: 写真を撮って, allow, photo on screen")
        run = subprocess.run(
            [sys.executable, os.path.join(gen, "tools", "qemu.py"), "--model", "fake", "--camera", sock,
             "--type", "写真を撮って", "--tap", "180,178", "--screenshot", shot],
            capture_output=True, text=True, timeout=300, cwd=gen)
    finally:
        proc.kill()
    took = "gen: camera: back took" in run.stdout
    print(f"{'ok  ' if took else 'FAIL'} gen took a photo from this source")
    if not took:
        print(run.stdout[-2000:])
        return False
    from PIL import Image  # noqa: PLC0415
    screen = Image.open(shot).convert("RGB")
    # The photo is drawn under the title, centred; its left half is red
    # and its right half green (tools/qemu.py's screen is 360 x 720).
    left, right = screen.getpixel((120, 140)), screen.getpixel((240, 140))
    red = left[0] > 180 and left[1] < 80
    green = right[1] > 160 and right[0] < 80
    print(f"{'ok  ' if red and green else 'FAIL'} the photo is on screen (left {left}, right {right})")
    return red and green


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gen", help="a gen checkout with the kernel built, for the end-to-end test")
    args = ap.parse_args()
    tmp = tempfile.mkdtemp()
    ok = protocol(tmp)
    if args.gen:
        ok = end_to_end(os.path.abspath(args.gen), tmp) and ok
    print("all tests passed" if ok else "some tests FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
