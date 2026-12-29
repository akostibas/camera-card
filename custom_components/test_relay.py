"""Watching a camera live uses the feed Home Assistant already holds (camera-card#87).

uv run --no-project --python 3.14 --with homeassistant==2026.12.2 --with reolink-aio==0.23.3 --with numpy \
    --with av --with PyTurboJPEG --with ha-ffmpeg python custom_components/test_relay.py   (needs ffmpeg)
"""
import asyncio
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import av

sys.path.insert(0, str(Path(__file__).parent.parent))
from custom_components.reolink import relay, rolling  # noqa: E402
from custom_components.reolink.camera import ReolinkCamera  # noqa: E402

PICTURE = ["-f", "lavfi", "-i", "testsrc=s=320x240:r=10", "-f", "lavfi", "-i", "sine=r=16000", "-c:v", "libx264", "-g", "40",
           "-bf", "0", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ac", "1"]  # keyframes 4s apart, as the NVR sends


def camera() -> tuple[subprocess.Popen, rolling.Feed]:
    """A made-up camera sending at live speed, and a feed holding it."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        at = f"tcp://127.0.0.1:{s.getsockname()[1]}"
    p = subprocess.Popen(["ffmpeg", "-v", "quiet", "-re", *PICTURE, "-f", "mpegts", f"{at}?listen=1"])
    time.sleep(1)
    return p, rolling.Feed("test", lambda: at).start()


class Viewer(threading.Thread):
    def __init__(self, url: str) -> None:
        super().__init__(daemon=True)
        self.url, self.got, self.first, self.ended = url, {"video": 0, "audio": 0}, None, False
        self.start()

    def run(self) -> None:
        began = time.time()
        with av.open(self.url, options={"probesize": "100000", "analyzeduration": "300000"}, timeout=10) as c:
            for p in c.demux():
                for f in p.decode() if p.size else ():
                    self.first = self.first or (time.time() - began, f.time)
                    self.got[p.stream.type] += 1
                    self.last = f.time
        self.ended = True


async def until(what, secs: float = 12) -> None:
    async with asyncio.timeout(secs):
        while not what():
            await asyncio.sleep(0.05)


async def main() -> None:
    r, stops = relay.RELAY, []
    hass = SimpleNamespace(bus=SimpleNamespace(async_listen_once=lambda _, fn: stops.append(fn)))
    await r.start(hass)
    await r.start(hass)  # every settings reload asks again
    assert len(stops) == 1

    async def nvr(ch, stream):
        return f"rtsp://{ch}/{stream}"
    shown = lambda stream: ReolinkCamera.stream_source(SimpleNamespace(  # noqa: E731
        entity_description=SimpleNamespace(stream=stream), _channel=5, _host=SimpleNamespace(api=SimpleNamespace(get_stream_source=nvr))))
    assert await shown("sub") == "rtsp://5/sub", "no feed held: the recorder's own"
    cam, feed = await asyncio.to_thread(camera)
    cam2 = None
    try:
        r.feeds[5] = feed
        await until(lambda: len(feed._packets) >= 35)  # its only keyframe is 3.5s old: the hardest moment to start
        url = await shown("sub")
        assert url.startswith("http://127.0.0.1:") and url == r.url(5) and await shown("main") == "rtsp://5/main"
        a, b = Viewer(url), Viewer(url)
        await until(lambda: a.got["video"] >= 60 and a.got["audio"] >= 20 and b.got["video"] >= 60)
        assert a.first[0] < 1.5, f"a picture at once, not at the next keyframe: {a.first}"
        assert a.last - a.first[1] < 60 / 10 - 2.5, "what was already past isn't played again at live speed"
        assert len(feed._taps) == 2
        try:
            await asyncio.to_thread(urllib.request.urlopen, url.rsplit("/", 1)[0] + "/5.ts")
            raise AssertionError("served to a guess")
        except urllib.error.HTTPError as err:
            assert err.code == 404
        feed.stop()  # a settings reload: whoever is watching is let go, and finds the new feed at the same address
        await until(lambda: a.ended and b.ended and not feed._taps, 5)
        cam2, r.feeds[5] = await asyncio.to_thread(camera)
        await until(lambda: r.feeds[5].codec and r.feeds[5].last)
        assert r.url(5) == url
        again = Viewer(url)
        await until(lambda: again.got["video"] >= 5)
        r.feeds[5].stop()
        r.feeds[5].last = time.time() - relay.STALE - 1
        assert await shown("sub") == "rtsp://5/sub", "a feed that went quiet isn't offered"
    finally:
        cam.terminate()
        cam2 and cam2.terminate()
    await stops[0](None)


with tempfile.TemporaryDirectory() as d:  # RTSP gives sound bare, with its setup apart: put together, it's what the camera sent
    ts, mp4 = str(Path(d, "a.ts")), str(Path(d, "a.mp4"))
    subprocess.run(["ffmpeg", "-v", "error", *PICTURE, "-t", "1", "-f", "mpegts", ts], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-i", ts, "-c", "copy", mp4], check=True)
    with av.open(ts) as x, av.open(mp4) as y:
        whole, bare = ([bytes(p) for p in c.demux(c.streams.audio[0]) if p.size] for c in (x, y))
        setup = bytes(y.streams.audio[0].codec_context.extradata)
    assert len(bare) > 5 and bare[0] != whole[0] and [relay.adts(setup, p) for p in bare] == whole
    assert [relay.adts(setup, p) for p in whole] == whole, "and left alone when it has its header"
asyncio.run(main())
print("relay: ok")
