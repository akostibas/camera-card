"""The last minute of a camera, held in memory as it arrives (camera-card#45).

A boxed view looks here first: the seconds around a detection are ready at once, where the NVR lists a
fresh recording only ~75s later. Packets are kept compressed (~0.3 Mbit/s small, ~3 full); they are
decoded only when someone asks: a second of the full stream takes a Raspberry Pi 5 ~0.27s, of the small
one ~0.01s (2026-12-29). Each feed reconnects by itself; a feed down a minute is logged.
"""
import io
import logging
import math
import threading
import time
from collections import deque

import av
import numpy as np

log = logging.getLogger(__name__)
KEEP = 60  # seconds held: keyframes came up to 7s apart (2026-12-03), and a box looks back 6s
QUIET = 60  # seconds without a packet before a feed is logged as down
SMALL = 640  # how wide the cameras' small streams are
EARS: dict[int, list] = {}  # channel -> who hears its feed's sound (sounds.py): called (wall seconds, av.AudioFrame or None)


class Feed:
    """One stream of one camera, kept in a thread of its own. `url` is a callable: the address can change."""

    def __init__(self, name: str, url, ears: list | None = None):
        self.name, self._url = name, url
        self._ears = [] if ears is None else ears  # shared, so one can start listening to a feed already up
        self._packets: deque = deque()  # (wall seconds, bytes, pts, keyframe)
        self._count = 0  # packets ever held, so a Reader knows which it has had
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.codec = None  # (name, extradata, time_base) of the stream now held
        self._sound_codec = None  # the same of its sound, if it has any
        self._taps: list = []  # who gets each piece as it arrives: listen()
        self.last = 0.0
        self._thread = threading.Thread(target=self._run, name=f"rolling {name}", daemon=True)

    def start(self) -> "Feed":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        down_since, told = time.time(), False
        while not self._stop.is_set():
            try:
                with av.open(self._url(), options={"rtsp_transport": "tcp", "timeout": "5000000"}, timeout=10) as c:
                    st = c.streams.video[0]
                    codec = (st.codec_context.name, bytes(st.codec_context.extradata or b""), st.time_base)
                    au = next((a for a in c.streams.audio if a.codec_context.name == "aac"), None)
                    with self._lock:
                        if codec != self.codec:
                            self._packets.clear()
                        self.codec = codec
                        self._sound_codec = au and ("aac", bytes(au.codec_context.extradata or b""), au.time_base)
                        self._tell(None)
                    self._sound(time.time(), None)
                    for p in c.demux(st, *c.streams.audio[:1]):
                        if self._stop.is_set():
                            return
                        if p.stream.type == "audio":
                            self._sound(time.time(), p)
                            if p.stream is au and p.size:
                                self._tell(("audio", bytes(p), p.pts, False))
                            continue
                        if not p.size or p.pts is None:
                            continue
                        now = time.time()
                        self._hold(now, bytes(p), p.pts, p.is_keyframe)
                        if told:
                            log.info("Camera feed %s is back", self.name)
                        down_since, told = None, False
            except Exception as err:  # noqa: BLE001 - any failure is a reconnect
                if down_since is None:
                    down_since = time.time()
                if not told and time.time() - down_since > QUIET:
                    log.warning("Camera feed %s down for a minute: %s", self.name, str(err).split("rtsp://")[0])
                    told = True
            finally:
                self._tell(None)
            if down_since is None:
                down_since = time.time()
            self._stop.wait(5)

    def _sound(self, now: float, packet) -> None:
        """Pass a piece of sound on (None: the stream starts afresh). Whatever goes wrong, the pictures keep coming."""
        if not self._ears:
            return
        try:
            frames = packet.decode() if packet else [None]
        except av.FFmpegError:
            return  # one bad packet
        for ear in list(self._ears):
            try:
                for f in frames:
                    ear(now, f)
            except Exception:  # noqa: BLE001
                log.exception("Camera feed %s: a listener failed and is off until the integration reloads", self.name)
                self._ears.remove(ear)

    def _hold(self, now: float, data: bytes, pts: int, key: bool) -> None:
        with self._lock:
            self._packets.append((now, data, pts, key))
            self._count += 1
            self.last = now
            self._tell(("video", data, pts, key))
            while self._packets and self._packets[0][0] < now - KEEP:
                self._packets.popleft()

    def _tell(self, piece) -> None:
        for tap in self._taps:
            tap(piece)

    def listen(self, tap) -> tuple[list, tuple, tuple | None]:
        """(packets since the newest keyframe, codec, sound's codec), and from then on tap(("video" or "audio", bytes, pts,
        keyframe)) for each piece as it arrives, from the feed's own thread; None when the stream ends or starts afresh."""
        with self._lock:
            self._taps.append(tap)
            at = next((i for i in range(len(self._packets) - 1, -1, -1) if self._packets[i][3]), len(self._packets))
            return list(self._packets)[at:], self.codec, self._sound_codec

    def unlisten(self, tap) -> None:
        with self._lock:
            self._taps.remove(tap)

    def covers(self, t0: float) -> bool:
        """Holds a keyframe at or before t0, so t0 onward can be decoded."""
        with self._lock:
            return any(k and w <= t0 for w, _, _, k in self._packets)

    def frames(self, t0: float, t1: float):
        """(wall seconds, av.VideoFrame) for t0..t1, decoded from the keyframe before t0. Blocking."""
        for at, f in Reader(self, t0).more(t1 + 2, last=True):  # decoders hold a frame or two back
            if at > t1:
                return
            yield at, f

    def latest(self, width: int = 1280, small: bool = False) -> tuple[float, bytes] | None:
        """(wall seconds, JPEG) of the newest frame held, or None before any. Blocking: decodes from a keyframe.
        small: a thumbnail, and from the full stream its newest keyframe (2s old at most), for a tenth of the work."""
        with self._lock:
            key = next((w for w, _, _, k in reversed(self._packets) if k), None)
        if key is None:
            return None
        last = None
        # to the end, not to a time: frames go by the camera's clock, and packets can arrive seconds late (#76)
        for last in self.frames(key, math.inf):
            if small and last[1].width >= 2 * SMALL:
                break
        if last is None:
            return None
        at, f = last
        w = min(SMALL if small else width, f.width)
        out = io.BytesIO()
        f.reformat(width=w, height=round(w * f.height / f.width / 2) * 2).to_image().save(out, "JPEG", quality=80)
        return at, out.getvalue()


class Reader:
    """A feed's frames from t0 on, each decoded once however often it's asked for more (#87)."""

    def __init__(self, feed: Feed, t0: float):
        self._feed, self._t0, self._dec = feed, t0, None

    def more(self, until: float = math.inf, last: bool = False):
        """(wall seconds, av.VideoFrame) of the packets come by `until` since the last call. Blocking.
        last: nobody will ask again, so the frames the decoder holds back come too."""
        with self._feed._lock:
            packets, codec, first = list(self._feed._packets), self._feed.codec, self._feed._count - len(self._feed._packets)
        if self._dec is None:
            starts = [i for i, (w, _, _, k) in enumerate(packets) if k and w <= self._t0]
            if not codec or not starts:
                return
            self._codec, self._next = codec, first + starts[-1]
            self._dec = av.CodecContext.create(codec[0], "r")
            if codec[1]:
                self._dec.extradata = codec[1]
            self._wall, _, self._pts, _ = packets[starts[-1]]
        elif codec != self._codec or self._next < first:  # another stream now, or a minute since the last call
            return
        for w, data, pts, _ in packets[self._next - first:]:
            if w > until:
                return
            self._next += 1
            pk = av.Packet(data)
            pk.pts, pk.time_base = pts, codec[2]
            yield from self._timed(self._dec.decode(pk), w)
        if last and packets:
            yield from self._timed(self._dec.decode(None), packets[-1][0])

    def _timed(self, frames, w: float):
        for f in frames:
            # by the stream's own clock from the keyframe: packets arrive in bursts
            at = self._wall + float((f.pts - self._pts) * self._codec[2]) if f.pts is not None else w
            if at >= self._t0:
                yield at, f


def grey_box(frame, box: list[float], side: int) -> np.ndarray:
    """The box of a decoded frame as side x side grey levels, as box_change.looks gives them. A full-size one is
    averaged down to the small stream's size first: the gate was set on that, and single pixels are noisier."""
    g = frame.to_ndarray(format="gray")
    h, w = g.shape
    x0, y0, x1, y1 = box
    crop = g[int(h * y0):max(int(h * y1), int(h * y0) + 1), int(w * x0):max(int(w * x1), int(w * x0) + 1)]
    if (n := min(w // SMALL, *crop.shape)) > 1:
        ch, cw = crop.shape[0] // n, crop.shape[1] // n
        crop = crop[:ch * n, :cw * n].reshape(ch, n, cw, n).mean(axis=(1, 3)).round().astype(np.uint8)
    ys = (np.arange(side) + 0.5) * crop.shape[0] / side
    xs = (np.arange(side) + 0.5) * crop.shape[1] / side
    return crop[ys.astype(int)][:, xs.astype(int)]
