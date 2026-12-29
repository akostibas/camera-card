"""A camera's last minute in memory finds the moment a box changed, and its picture (camera-card#45).

uv run --no-project --python 3.14 --with homeassistant==2026.12.2 --with reolink-aio==0.23.3 --with numpy \
    --with av --with PyTurboJPEG --with ha-ffmpeg python custom_components/test_rolling.py   (needs ffmpeg)
"""
import asyncio
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import av
import numpy as np

sys.path.insert(0, str(Path(__file__).parent.parent))
from custom_components.reolink import alert_frames, rolling  # noqa: E402


def fed(mp4: str, wall0: float, late: float = 0, after: float = 9) -> rolling.Feed:
    """A feed holding mp4 as if it had arrived live from wall0 on, all from `after` seconds in being `late`."""
    f = rolling.Feed("test", lambda: mp4)
    with av.open(mp4) as c:
        st = c.streams.video[0]
        f.codec = (st.codec_context.name, bytes(st.codec_context.extradata or b""), st.time_base)
        for p in c.demux(st):
            if p.size:
                at = float(p.pts * st.time_base)
                f._hold(wall0 + at + (late if at >= after else 0), bytes(p), p.pts, p.is_keyframe)
    return f


with tempfile.TemporaryDirectory() as d:
    sub, main = str(Path(d, "sub.mp4")), str(Path(d, "main.mp4"))
    # 12s of grey yard, a dark "arm" in the lower-left from 7s to 8s, keyframes 4s apart as the NVR sends
    for out, size, rate in ((sub, "320x240", 10), (main, "1280x960", 20)):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=c=0x707070:s={size}:r={rate}:d=12",
                        "-vf", "drawbox=x=iw/8:y=ih*5/8:w=iw/8:h=ih/6:c=0x202020:t=fill:enable='between(t,7,8)'",
                        "-c:v", "libx264", "-g", str(4 * rate), "-sc_threshold", "0", "-pix_fmt", "yuv420p", out], check=True)
    now = 1_000_000.0  # wall seconds the clips "arrived" from; the detection is 6s in
    s, m = fed(sub, now), fed(main, now)
    box = [0.1, 0.55, 0.4, 0.95]
    assert s.covers(now + 0.5) and not s.covers(now - 1)
    for feed, wide in ((s, 320), (m, 640)):  # whichever stream the camera's one feed is (#87)
        got = alert_frames.HeldBox(feed, box, now + 0.5).pictures(now + 11.5, Path(d, "pics"), width=640)
        assert got["files"] and all(6.25 <= t <= 7.75 for t in got["times"]), got
        assert len(got["scores"]) == 44 and [i for i, sc in enumerate(got["scores"]) if sc > 0.1] == [26, 27, 28, 29, 30], got["scores"]
        assert av.open(got["best"]).streams.video[0].codec_context.width == wide, "at the width asked, never blown up"
        calm = alert_frames.HeldBox(feed, [0.6, 0.1, 0.95, 0.5], now + 0.5).pictures(now + 11.5, Path(d, "pics"))
        assert calm["files"] == [], "elsewhere: nothing to ask about"
    assert alert_frames.HeldBox(rolling.Feed("empty", lambda: ""), box, now).pictures(now + 5, Path(d, "pics")) is None
    # Asked again every second of a visit, while the video still comes: the same answer, each frame decoded once (#87)
    live, held, watch, sizes = rolling.Feed("live", lambda: ""), list(m._packets), None, []
    live.codec = m.codec
    timed, decoded = rolling.Reader._timed, []
    rolling.Reader._timed = lambda self, frames, w: decoded.extend(f.pts for f in frames) or timed(self, frames, w)
    for upto in range(2, 13):
        for w, data, pts, key in [x for x in held if now + upto - 1 <= x[0] < now + upto or (upto == 2 and x[0] < now + 1)]:
            live._hold(w, data, pts, key)
        watch = watch or alert_frames.HeldBox(live, box, now + 0.5)
        sizes.append(len(watch.scores(now + upto - 0.5)))
    assert sizes == [4 * n for n in range(1, 12)], sizes
    rolling.Reader._timed = timed
    assert 200 < len(decoded) == len(set(decoded)), "a frame decoded twice"
    assert watch.scores(now + 11.5) == alert_frames.HeldBox(m, box, now + 0.5).scores(now + 11.5), "as if read in one go"
    # A full-size picture is averaged down to the small stream's size, so single noisy pixels don't count as change
    noisy = av.VideoFrame.from_ndarray(np.random.default_rng(1).integers(0, 256, (1920, 2560), np.uint8), format="gray")
    assert rolling.grey_box(noisy, box, 64).std() < 25 < rolling.grey_box(noisy.reformat(width=640, height=480, interpolation="POINT"), box, 64).std()
    # The seconds around a detection, for an alert (#67): evenly spaced, in order, from its one feed
    alert_frames.FRAME_DIR, alert_frames.FEEDS[2], alert_frames.FEEDS[3] = Path(d, "held"), m, s
    big = alert_frames.held_frames(2, now + 5, now + 11, 7, width=640)
    assert len(big) == 7 and all(next(av.open(f).decode(video=0)).width == 640 for f in big), "sharp where the full stream is held"
    files = alert_frames.held_frames(3, now + 5, now + 11, 7)
    dark = []
    for f in files:
        frame = next(av.open(f).decode(video=0))
        assert frame.width == 320, "never blown up"
        dark.append(bool(rolling.grey_box(frame, [0.14, 0.65, 0.24, 0.77], 8).mean() < 80))
    assert dark == [False, False, True, True, False, False, False], ("the arm is there from 7s to 8s", dark)
    assert alert_frames.held_frames(3, now - 5, now + 1, 7) == [], "from before the feed began: the live ones must do"
    assert alert_frames.held_frames(4, now + 5, now + 11, 7) == [], "a camera with no feed"
    at, jpg = m.latest(width=640)
    assert now + 11 < at <= now + 12 and jpg[:2] == b"\xff\xd8", "the newest frame, as a JPEG (#43)"
    small_at, small = m.latest(small=True)
    assert small_at == now + 8 and len(small) < len(m.latest()[1]), "a thumbnail of the full stream: its newest keyframe"
    assert s.latest(small=True)[0] > now + 11, "the small stream is cheap to read to the end"
    for late in (0.9, 1.1, 2.5, 8):  # a busy computer reads its cameras late: still the newest frame held (#76)
        got = fed(sub, now, late).latest()
        assert got and now + 11.5 < got[0] <= now + 12, f"{late} s late: {got and got[0] - now}"
    got = fed(sub, now, 2.5, after=8).latest()  # its last keyframe late too, so timed from when that came
    assert got and now + 14 < got[0] <= now + 14.5, got and got[0] - now
    assert rolling.Feed("empty", lambda: "").latest() is None

    # One stream a camera (#87), the full one where asked, and its sound goes to whoever listens to that camera
    class Quiet(rolling.Feed):
        def start(self):
            return self

    async def url(ch, stream):
        return None if ch == 9 else f"rtsp://{ch}/{stream}"

    async def no_wait(_):
        pass
    alert_frames.FEEDS.clear()
    alert_frames.asyncio, alert_frames.rolling.Feed = SimpleNamespace(sleep=no_wait), Quiet
    alert_frames.RELAY = SimpleNamespace(start=no_wait)  # test_relay.py has it
    feeds = asyncio.run(alert_frames.start_feeds(None, SimpleNamespace(api=SimpleNamespace(channels=[1, 5, 9], get_rtsp_stream_source=url)), {5}))
    assert {ch: f._url() for ch, f in alert_frames.FEEDS.items()} == {1: "rtsp://1/sub", 5: "rtsp://5/main"}
    assert all(alert_frames.FEEDS[ch]._ears is rolling.EARS[ch] for ch in (1, 5))
    alert_frames.stop_feeds(feeds)
    assert not alert_frames.FEEDS
    print("rolling: ok")
