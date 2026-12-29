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
    only = alert_frames.held_box(s, now + 0.5, now + 11.5, box, Path(d, "pics"), pictures=0)
    assert only["files"] == [] and max(only["scores"]) > 0.1, "scores alone: nothing decoded in full"
    got = alert_frames.held_box(s, now + 0.5, now + 11.5, box, Path(d, "pics"), width=640)
    assert got["files"] and all(6.25 <= t <= 7.75 for t in got["times"]), got
    assert av.open(got["best"]).streams.video[0].codec_context.width == 320, "never blown up"
    calm = alert_frames.held_box(s, now + 0.5, now + 11.5, [0.6, 0.1, 0.95, 0.5], Path(d, "pics"))
    assert calm["files"] == [], "elsewhere: nothing to ask about"
    assert alert_frames.held_box(rolling.Feed("empty", lambda: ""), now, now + 5, box, Path(d, "pics")) is None
    # The seconds around a detection, for an alert (#67): evenly spaced, in order
    alert_frames.FRAME_DIR, alert_frames.FEEDS[3] = Path(d, "held"), s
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
    for late in (0.9, 1.1, 2.5, 8):  # a busy computer reads its cameras late: still the newest frame held (#76)
        got = fed(sub, now, late).latest()
        assert got and now + 11.5 < got[0] <= now + 12, f"{late} s late: {got and got[0] - now}"
    got = fed(sub, now, 2.5, after=8).latest()  # its last keyframe late too, so timed from when that came
    assert got and now + 14 < got[0] <= now + 14.5, got and got[0] - now
    assert rolling.Feed("empty", lambda: "").latest() is None

    # One stream a camera, its small one, whatever needs it (#87); its sound goes to whoever listens to that camera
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
    feeds = asyncio.run(alert_frames.start_feeds(None, SimpleNamespace(api=SimpleNamespace(channels=[1, 5, 9], get_rtsp_stream_source=url))))
    assert {ch: f._url() for ch, f in alert_frames.FEEDS.items()} == {1: "rtsp://1/sub", 5: "rtsp://5/sub"}
    assert all(alert_frames.FEEDS[ch]._ears is rolling.EARS[ch] for ch in (1, 5))
    alert_frames.stop_feeds(feeds)
    assert not alert_frames.FEEDS
    print("rolling: ok")
