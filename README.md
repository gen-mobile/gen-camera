# gen-camera

The camera for [gen](https://github.com/chigichan24/gen): frame sources
that answer gen's `camera#capture`, and a checker for them.

gen has the camera as two device Functions, `camera#info` and
`camera#capture`. It asks the user before the first photo (the camera is a
sensor), keeps each photo in its own memory, and gives the model only a
`gen-photo:` URL to show in an A2UI `Image`, never the pixels. Where the
pixels come from is a **frame source** on the other end of a link, speaking
`gen-camera/1`. This repository holds the frame sources. The protocol and
gen's side are defined in gen's
[docs/camera.md](https://github.com/chigichan24/gen/blob/main/docs/camera.md).

gen-camera is one of gen's official per-capability packages (`gen-XXX`).
How packages are grouped ("sensors", "media") is up to
[gen-registry](https://github.com/chigichan24/gen-registry)'s index, not
an abstract layer in gen. The camera Functions are device Functions, so
they are never shipped in a registry bundle; a Cell that wants a photo is
granted `camera#capture`, and the registry refuses it on a device that has
no camera.

| Typed "写真を撮って" | After "許可する" |
| --- | --- |
| ![gen asks for the camera](https://raw.githubusercontent.com/chigichan24/gen/main/docs/images/camera-permission.png) | ![The photo on screen](https://raw.githubusercontent.com/chigichan24/gen/main/docs/images/camera-photo.png) |

## What is here

| Path | What it is |
| --- | --- |
| `source/gen_camera_source.py` | The frame source. Inputs: `testcard`, `image:PATH`, `mac[:N]` (a Mac's camera), `v4l2[:DEVICE]` (a Linux camera). It reaches gen on a Unix socket (QEMU) or a TCP port (the phone, through `adb forward`) |
| `tools/camera_check.py` | Plays gen against a source and checks every answer: hello, frame sizes within the box, `width*height*3` bytes of base64 RGB, ids echoed, errors for bad requests |
| `tests/run_tests.py` | `camera_check.py` on each input, and with `--gen PATH`, gen on QEMU taking a photo from this source and showing it |

Python 3 only. The `image`, `mac` and `v4l2` inputs need
[ffmpeg](https://ffmpeg.org/); the test card needs nothing.

ffmpeg is not part of this repository: the source runs the `ffmpeg` command
that you installed (Homebrew, apt), as a separate program, for one frame at
a time. Nothing here bundles, copies or links ffmpeg or its libraries
(libav*), so ffmpeg's licence (LGPL, or GPL for some builds) puts no
conditions on this repository's code. If you redistribute ffmpeg together
with it, ffmpeg's own licence applies to that copy.

## Running it

gen on QEMU (from a gen checkout, kernel built):

```sh
source/gen_camera_source.py --listen /tmp/camera.sock mac      # or testcard, image:photo.jpg
# in gen:
tools/qemu.py --model fake --camera /tmp/camera.sock --type 写真を撮って
```

Tap "許可する" (allow) on gen's prompt, and the photo is on the screen.

gen on a Pixel 8 (gen's docs/hardware.md), over the debug bridge:

```sh
adb forward tcp:7002 localabstract:gen-camera
source/gen_camera_source.py --connect tcp:127.0.0.1:7002 mac
```

The source reconnects whenever gen restarts. On a Mac the first capture
makes macOS ask whether the terminal may use the camera.

The phone's own cameras are not used yet: they need a sensor and ISP driver
in gen, which replaces the frame source and leaves the Functions as they
are.

## Checks

```sh
tests/run_tests.py --gen ../gen     # protocol checks, then gen end to end on QEMU
tools/camera_check.py unix:/tmp/camera.sock   # any running source
```

gen itself checks its side with Kani proofs (frames are accepted only if
their size adds up; scaling and drawing stay in bounds; the camera asks the
user first) and its `camera` conformance suite.

## License

Apache License 2.0, as gen.
