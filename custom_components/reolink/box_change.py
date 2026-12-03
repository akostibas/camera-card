"""How much a view's box changed over a piece of recording (camera-card#45): free, before any model call.

Decodes every frame of the box at a few per second from the camera's small stream and compares each with
the box's look before anyone arrived (the recording starts ~8s before a detection). A gate, not a judge:
it only spares the model a box where nothing happened.
"""
import subprocess

import numpy as np

FPS = 4  # box looks per second
SIDE = 64  # the box, scaled to SIDE x SIDE grey pixels
LEVEL = 24  # a pixel changed when it moved this many grey levels (of 255), after the box's overall shift
BASELINE = 1.5  # seconds at the start of the cut taken as the box's empty look
GATE = 0.07  # share of the box that must change: the mailbox (2026-12-03) went 13-21% for hands, 2-5% for passers-by and rain


def looks(mp4: str, box: list[float]) -> np.ndarray:
    """The box at FPS per second, as an (n, SIDE, SIDE) array of grey levels."""
    x0, y0, x1, y1 = box
    vf = (f"crop=iw*{x1 - x0:.4f}:ih*{y1 - y0:.4f}:iw*{x0:.4f}:ih*{y0:.4f},"
          f"fps={FPS},scale={SIDE}:{SIDE},format=gray")
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", mp4, "-vf", vf, "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, SIDE, SIDE)


def stills(files: list[str], box: list[float]) -> np.ndarray:
    """The box in each picture, as looks() gives it."""
    if not files:
        return np.zeros((0, SIDE, SIDE), np.uint8)
    x0, y0, x1, y1 = box
    crop = f"crop=iw*{x1 - x0:.4f}:ih*{y1 - y0:.4f}:iw*{x0:.4f}:ih*{y0:.4f},scale={SIDE}:{SIDE},format=gray"
    raw = b"".join(subprocess.run(["ffmpeg", "-v", "error", "-i", f, "-vf", crop, "-f", "rawvideo", "-"],
                                  capture_output=True, check=True).stdout for f in files)
    return np.frombuffer(raw, np.uint8).reshape(-1, SIDE, SIDE)


def changed(frames: np.ndarray, base: int = int(BASELINE * FPS)) -> list[float]:
    """Each look's share of the box that changed from its empty look, the median of the first `base`
    looks. A cloud dims the whole box evenly, so each look's overall shift is taken out first."""
    if not len(frames):
        return []
    base = np.median(frames[:max(1, base)], axis=0)
    out = []
    for f in frames.astype(np.int16):
        d = f - base
        out.append(round(float((np.abs(d - np.median(d)) > LEVEL).mean()), 4))
    return out


def moments(scores: list[float], gate: float = GATE) -> list[float]:
    """Seconds into the cut of each look past the gate."""
    return [i / FPS for i, s in enumerate(scores) if s >= gate]


if __name__ == "__main__":  # python3 box_change.py: needs ffmpeg
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as d:
        mp4 = str(Path(d, "t.mp4"))
        # 6s of grey yard, a dark "arm" in the lower-left box from 3s to 4s, a brightness drift throughout
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=0x707070:s=320x240:r=10:d=6",
                        "-vf", "drawbox=x=40:y=150:w=40:h=40:c=0x202020:t=fill:enable='between(t,3,4)',"
                        "eq=brightness='0.04*t/6'", "-pix_fmt", "yuv420p", mp4], check=True)
        box = [0.1, 0.55, 0.4, 0.95]  # around the arm
        s = changed(looks(mp4, box))
        assert len(s) == 6 * FPS, len(s)
        hit = moments(s)
        assert hit and all(2.75 <= t <= 4.25 for t in hit), (hit, s)
        assert max(s) > 0.1, "the arm fills a good part of the box"
        assert moments(changed(looks(mp4, [0.6, 0.1, 0.95, 0.5]))) == [], "elsewhere: nothing, drift and all"
        pics = []
        for t in (0.5, 1.5, 3.5, 5.5):  # pictures before, during and after the arm
            pics.append(str(Path(d, f"{t}.jpg")))
            subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", mp4, "-frames:v", "1", pics[-1]], check=True)
        s = changed(stills(pics, box), base=2)
        assert s[2] > 0.1 and max(s[:2] + s[3:]) < GATE, s
    assert changed(np.zeros((0, SIDE, SIDE), np.uint8)) == []
    print("box change: ok")
