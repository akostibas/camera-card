"""A camera's held feed given out again on this machine, so watching it live opens nothing more on the recorder (#87)."""
from __future__ import annotations

import asyncio
import secrets
import time

from typing import TYPE_CHECKING

from aiohttp import web

from homeassistant.const import EVENT_HOMEASSISTANT_STOP

from .mpegts import TsMux

if TYPE_CHECKING:  # rolling brings numpy and av, and the camera entities load this at startup
    from homeassistant.core import HomeAssistant

    from .rolling import Feed

STALE = 10  # seconds without a picture before viewers are sent to the recorder instead
BEHIND = 600  # pieces a viewer may fall behind, some 20s, before it's let go


def adts(config: bytes, data: bytes) -> bytes:
    """One AAC frame with the header MPEG-TS wants, from the stream's own AudioSpecificConfig."""
    if len(config) < 2 or data[:1] == b"\xff" and data[1:2] and data[1] & 0xF6 == 0xF0:
        return data  # it has one already
    kind, rate, chans, n = config[0] >> 3, (config[0] & 7) << 1 | config[1] >> 7, config[1] >> 3 & 15, len(data) + 7
    return bytes((0xFF, 0xF1, (kind - 1 & 3) << 6 | rate << 2 | chans >> 2, (chans & 3) << 6 | n >> 11, n >> 3 & 0xFF, (n & 7) << 5 | 0x1F, 0xFC)) + data


class Relay:
    """Serves on 127.0.0.1 only, each channel at an address nobody can guess. The addresses last as long as Home
    Assistant runs: a settings reload replaces the feeds, and whoever is watching finds the new one."""

    def __init__(self) -> None:
        self.feeds: dict[int, Feed] = {}
        self._keys: dict[int, str] = {}
        self._port = 0

    async def start(self, hass: HomeAssistant) -> None:
        if self._port:
            return
        app = web.Application()
        app.router.add_get("/{key}.ts", self._serve)
        runner = web.AppRunner(app, access_log=None, handler_cancellation=True, shutdown_timeout=1)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        self._port = runner.addresses[0][1]

        async def _stop(_event) -> None:
            await runner.cleanup()

        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _stop)

    def url(self, ch: int) -> str | None:
        """Where to watch this channel's feed; None when there's none, or it isn't bringing pictures just now."""
        feed = self.feeds.get(ch)
        if not self._port or feed is None or time.time() - feed.last > STALE:
            return None
        return f"http://127.0.0.1:{self._port}/{self._keys.setdefault(ch, secrets.token_urlsafe(24))}.ts"

    async def _serve(self, request: web.Request) -> web.StreamResponse:
        ch = next((c for c, k in self._keys.items() if k == request.match_info["key"]), None)
        if (feed := self.feeds.get(ch)) is None or not feed.codec:
            raise web.HTTPNotFound
        loop, q = asyncio.get_running_loop(), asyncio.Queue()

        def tap(piece) -> None:
            loop.call_soon_threadsafe(q.put_nowait, piece)

        out = web.StreamResponse(headers={"Content-Type": "video/mp2t", "Cache-Control": "no-store"})
        await out.prepare(request)
        held, codec, sound = feed.listen(tap)
        try:
            mux = TsMux(codec[0] == "hevc", sound is not None)
            await out.write(mux.header)
            # from the newest keyframe, so there's a picture at once: what's already past runs 1ms a frame, up to now
            for i, (_, data, _, key) in enumerate(held):
                await out.write(mux.video(_whole(codec, data, key), _us(codec, held[-1][2]) - (len(held) - 1 - i) * 1000))
            while (piece := await q.get()) is not None and q.qsize() < BEHIND:
                kind, data, pts, key = piece
                if kind == "video":
                    await out.write(mux.video(_whole(codec, data, key), _us(codec, pts)))
                elif sound:
                    await out.write(mux.audio(adts(sound[1], data)))
        except ConnectionError:
            pass  # they stopped watching
        finally:
            feed.unlisten(tap)
        return out


def _us(codec, pts: int) -> int:
    return int(pts * codec[2] * 1_000_000) % 2**32


def _whole(codec, data: bytes, key: bool) -> bytes:
    """A keyframe with the stream's setup in front, which RTSP tells only once."""
    return codec[1] + data if key and codec[1][:3] in (b"\0\0\0", b"\0\0\1") else data


RELAY = Relay()
