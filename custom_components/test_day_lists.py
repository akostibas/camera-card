"""The oldest day's recording list is ready before anyone asks, and kept right as the NVR overwrites it (#83), without
holding up today's after a restart (#84). Free.

uv run --no-project --python 3.14 --with homeassistant==2026.12.2 --with reolink-aio==0.23.3 --with numpy \
    --with av --with PyTurboJPEG --with ha-ffmpeg python custom_components/test_day_lists.py
"""
import asyncio
import datetime as dt
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from custom_components.reolink import media_source as ms  # noqa: E402

TODAY = dt.date(2026, 12, 29)
day = lambda n: TODAY - dt.timedelta(days=n)  # noqa: E731


class File:
    def __init__(self, data, tz=None):
        self.data, self.bc_triggers = data, None


class Nvr:
    """Two cameras with footage from `oldest` on; each search is noted, and fails or waits when told to."""

    def __init__(self):
        self.oldest, self.searched, self.left, self.down, self.hold = day(4), [], 5, False, None
        self.api = SimpleNamespace(channels=[0, 1], baichuan=None, time=lambda: dt.datetime.combine(TODAY, dt.time(9)),
                                   timezone=lambda: None, camera_name=str, request_vod_files=self.search)

    async def search(self, ch, start, end, **_):
        self.searched.append((ch, start.date()))
        if self.hold:
            await self.hold.wait()
        if self.down:
            raise OSError("NVR hiccup")
        return None, [File({"n": i}) for i in range(self.left if start.date() == self.oldest else 9)]


async def main() -> None:
    nvr, passes = Nvr(), asyncio.Queue()
    entry = SimpleNamespace(entry_id="nvr")
    loaded = [entry]

    async def run(fn, *a):
        return fn(*a)

    hass = SimpleNamespace(async_add_executor_job=run, config_entries=SimpleNamespace(async_loaded_entries=lambda _: list(loaded)))

    async def footage(_bc, _ch, today):
        return {day(n) for n in range((today - nvr.oldest).days + 1)}

    async def between_passes(_seconds):  # the warmer's hourly sleep: a pass is over, and the next waits for go
        go = asyncio.Event()
        passes.put_nowait(go)
        await go.wait()

    ms.get_host, ms.days_with_footage, ms.VOD_file = lambda *_: nvr, footage, File
    ms.asyncio = SimpleNamespace(**{k: getattr(asyncio, k) for k in ("ensure_future", "shield", "Future")}, sleep=between_passes)
    source = ms.ReolinkVODMediaSource(hass)
    ask = lambda ch, d: source._async_day_vods("nvr", ch, ms.WARM_STREAM, d.year, d.month, d.day)  # noqa: E731

    async def one_pass(go=None):
        nvr.searched.clear()
        go.set() if go else None
        return await asyncio.wait_for(passes.get(), 5)

    def restart():
        ms._FINISHED_DAY_VODS.clear(), ms._LATEST.clear(), ms.OLDEST_DAY.clear()
        return asyncio.create_task(source.async_warm())

    warmer = restart()
    go = await one_pass()
    assert nvr.searched == [(ch, day(n)) for ch in (0, 1) for n in (1, 2, 3, 4)], f"each finished day once, newest first: {nvr.searched}"
    nvr.searched.clear()
    assert [len(await ask(ch, day(4))) for ch in (0, 1)] == [5, 5] and not nvr.searched, "nobody waits for the oldest day"

    nvr.left = 2  # part of it is overwritten
    saved = ms._VOD_CACHE_FILE.stat().st_mtime_ns
    go = await one_pass(go)
    assert nvr.searched == [(0, day(4)), (1, day(4))], f"later passes only search the oldest day again: {nvr.searched}"
    nvr.searched.clear()
    assert len(await ask(0, day(4))) == 2 and not nvr.searched, "what's overwritten drops out of its list"
    assert ms._VOD_CACHE_FILE.stat().st_mtime_ns == saved, "which isn't worth saving every hour"

    nvr.hold = asyncio.Event()  # the search is slow, and someone asks meanwhile
    going = asyncio.create_task(one_pass(go))
    while not nvr.searched:
        await asyncio.sleep(0)
    assert len(await asyncio.wait_for(ask(0, day(4)), 1)) == 2, "answered from the last list while it's searched again"
    nvr.down = True
    nvr.hold.set()
    go = await going
    nvr.searched.clear()
    assert len(await ask(0, day(4))) == 2 and not nvr.searched, "and still when that search fails"

    nvr.down, nvr.hold, nvr.oldest = False, None, day(3)  # the oldest day is gone
    go = await one_pass(go)
    assert nvr.searched == [(0, day(3)), (1, day(3))], nvr.searched
    assert min(dt.date(*k[3:6]) for k in ms._FINISHED_DAY_VODS) == day(3), "its list goes too"

    warmer.cancel()  # Home Assistant restarts, and the cameras take a moment to load
    loaded.clear()
    warmer = restart()
    go = await one_pass()
    loaded.append(entry)
    go = await one_pass(go)
    assert not nvr.searched, f"nothing is searched while today's lists are being fetched (#84): {nvr.searched}"
    assert len(await ask(0, day(3))) == 2 and not nvr.searched, "the oldest day is ready at once, from the saved lists"
    await one_pass(go)
    assert nvr.searched == [(0, day(3)), (1, day(3))], f"and searched again on the next pass: {nvr.searched}"
    warmer.cancel()


with tempfile.TemporaryDirectory() as d:
    ms._VOD_CACHE_FILE = Path(d, "vods.pickle")
    asyncio.run(asyncio.wait_for(main(), 30))
print("the oldest day's recordings are ready before anyone asks: ok")
