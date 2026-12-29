"""reolink.save_keyframes: a recording range as keyframe JPEGs, for describing camera alerts.

Not part of upstream HA: added by camera-card. Works on a recording still in progress.
Keyframes only (~1 per 2s) because decoding the full 4K stream takes ~10s on a small host; this takes ~1s.
With `focus` (a detection sensor), returns only `pictures` keyframes, chosen from while that sensor was on.

held_box, held_frames: the same from the cameras' last minute, held in memory (rolling.py): no waiting on the NVR.

reolink.box_frames: the same for a view's box (camera-card#45): how much the box changed, from the small
stream, and the keyframes from when it did. No keyframes when nothing in the box changed.
"""
import asyncio
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import probatio
from reolink_aio.exceptions import ReolinkError

from homeassistant.components.recorder import get_instance, history
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .baichuan_cut import CUT_LOCK, download_cut, to_mp4
import numpy as np

from . import rolling
from .box_change import FPS, GATE, SIDE, changed, looks, moments, stills
from .const import DOMAIN
from .keyframe_pick import pick, windows
from .util import get_host

FRAME_DIR = Path("/cache/alert_frames")  # HDD mount; the container's /tmp is on the SD card
TIMEOUT = 20  # a long playback cut can hold CUT_LOCK; give up so the alert still goes out
KEEP = 30 * 60  # seconds a call's pictures stay; the slowest reader is describe.py, well under a minute
FEEDS: dict[tuple[int, str], rolling.Feed] = {}  # (channel, "sub" or "main"): what start_feeds holds


def _prune(parent: Path) -> None:
    """Drops earlier calls' folders once their readers are surely done."""
    cutoff = time.time() - KEEP
    for d in parent.iterdir():
        if d.is_dir() and d.stat().st_mtime < cutoff:
            shutil.rmtree(d, ignore_errors=True)


def _folder(parent: Path) -> Path:
    # A folder per call: a shared one let one alert's pictures overwrite another's before Gemini read them
    parent.mkdir(parents=True, exist_ok=True)
    _prune(parent)
    out = Path(tempfile.mkdtemp(dir=parent))
    out.chmod(0o755)  # mkdtemp makes it owner-only; bin/testdata copies pictures off the host over ssh
    return out


def _keyframes(media: bytes, parent: Path, width: int) -> tuple[list[str], list[float]]:
    """The keyframe JPEGs, and each one's seconds from the start of the cut."""
    out = _folder(parent)
    to_mp4(media, f"{out}/clip.mp4")
    try:
        times = subprocess.run(["ffprobe", "-v", "error", "-skip_frame", "nokey", "-select_streams", "v:0",
                                "-show_entries", "frame=pts_time", "-of", "csv=p=0", f"{out}/clip.mp4"],
                               capture_output=True, text=True, check=True).stdout.split()
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-skip_frame", "nokey", "-i", f"{out}/clip.mp4",
                        "-vf", f"scale={width}:-2", "-fps_mode", "vfr", "-q:v", "4", f"{out}/k%02d.jpg"], check=True)
    finally:
        Path(f"{out}/clip.mp4").unlink(missing_ok=True)
    # by number: as text, k100 sorts before k11 and every picture past k10 gets another's time
    files = [str(f) for f in sorted(out.glob("k*.jpg"), key=lambda f: int(f.stem[1:]))]
    if len(times) != len(files):
        raise OSError(f"{len(files)} keyframes but {len(times)} times")
    return files, [float(t) for t in times]


def _box_scores(media: bytes, parent: Path, box: list[float]) -> list[float]:
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent) as d:
        to_mp4(media, f"{d}/sub.mp4")
        return changed(looks(f"{d}/sub.mp4", box))


def chosen_keyframes(kscores: list[float], n: int) -> list[int]:
    """Up to n keyframes where the box changed most, in time order. Scored on the keyframes themselves:
    the small stream's cut began 4s before the full one's on 2026-12-03, and its times picked the wrong ones."""
    ranked = sorted(range(len(kscores)), key=lambda i: -kscores[i])
    return sorted(i for i in ranked[:n] if kscores[i] >= GATE / 2) or ranked[:1]


def _keyframe_scores(files: list[str], box: list[float]) -> list[float]:
    return changed(stills(files, box), base=2)  # the two keyframes before the detection: PRE is 6s


def _nearest(src: rolling.Feed, want: list[float]) -> dict[int, tuple[float, object]]:
    """Index in want (wall seconds, in order) -> the (wall, frame) held closest to it."""
    near: dict[int, tuple[float, object]] = {}
    for w, f in src.frames(want[0] - 0.5, want[-1] + 0.5):
        for j, t in enumerate(want):
            if j not in near or abs(w - t) < abs(near[j][0] - t):
                near[j] = (w, f)
    return near


def _save(frame, path: str, width: int) -> str:
    w = min(width, frame.width)
    frame.reformat(width=w, height=round(w * frame.height / frame.width / 2) * 2).to_image().save(path, quality=85)
    return path


def held_frames(ch: int, t0: float, t1: float, pictures: int, width: int = 1280) -> list[str]:
    """Evenly spaced pictures from t0 to t1 (wall seconds) of a camera's last minute; none if it isn't held. Blocking.
    The small stream even where the full one is held: decoding seconds of 4K would hold up the alert."""
    sub = FEEDS.get((ch, "sub"))
    want = [t0 + (t1 - t0) * i / (pictures - 1) for i in range(pictures)]
    if not sub or not (near := _nearest(sub, want)):
        return []
    out, frames = _folder(FRAME_DIR / f"ch{ch}"), {w: f for w, f in near.values()}  # a stalled feed: one frame, once
    return [_save(frames[w], f"{out}/h{i:02d}.jpg", width) for i, w in enumerate(sorted(frames))]


def held_box(sub: rolling.Feed, main: rolling.Feed | None, t0: float, t1: float, box: list[float],
             parent: Path, width: int = 1920, pictures: int = 6, gate: float = GATE) -> dict | None:
    """box_frames from the feeds in memory, t0..t1 in wall seconds; None if the small feed hasn't them.
    With pictures 0, only the scores: cheap enough to ask every few seconds while a visit goes on."""
    got = [(w, rolling.grey_box(f, box, SIDE)) for w, f in sub.frames(t0, t1)]
    if not got:
        return None
    walls = np.array([w for w, _ in got])
    scores = changed(np.stack([got[int(np.abs(walls - t).argmin())][1] for t in np.arange(t0, t1, 1 / FPS)]))
    hits = [i for i, sc in enumerate(scores) if sc >= gate]
    if not hits or not pictures:
        return {"scores": scores, "files": [], "times": [], "best": None}
    chosen: list[int] = []
    for i in sorted(hits, key=lambda i: -scores[i]):
        if all(abs(i - j) >= FPS for j in chosen):  # a second apart: neighbours show the same thing
            chosen.append(i)
    chosen = sorted(chosen[:pictures])
    want = [t0 + i / FPS for i in chosen]
    near = _nearest(main if main and main.covers(want[0]) else sub, want)
    out, files, kept = _folder(parent), [], sorted(near)
    for j in kept:
        files.append(_save(near[j][1], f"{out}/m{j:02d}.jpg", width))
    if not files:
        return {"scores": scores, "files": [], "times": [], "best": None}
    best = max(range(len(files)), key=lambda k: scores[chosen[kept[k]]])
    return {"scores": scores, "files": files, "times": [near[j][0] - t0 for j in kept],
            "kscores": [scores[chosen[j]] for j in kept], "best": files[best]}


async def start_feeds(hass: HomeAssistant, host, mains: set[int]) -> list[rolling.Feed]:
    """Hold every camera's small stream, and the full one of each channel in mains, in FEEDS."""
    started = []
    for ch in host.api.channels:
        for stream in ("sub", "main") if ch in mains else ("sub",):
            if (ch, stream) in FEEDS or not (url := await host.api.get_rtsp_stream_source(ch, stream)):
                continue
            FEEDS[ch, stream] = rolling.Feed(f"ch{ch} {stream}", lambda u=url: u,
                                               rolling.EARS.setdefault(ch, []) if stream == "sub" else None).start()
            started.append(FEEDS[ch, stream])
            await asyncio.sleep(2)  # the NVR refused streams all opened in the same instant (2026-12-03)
    return started


def stop_feeds(feeds: list[rolling.Feed]) -> None:
    for key, f in list(FEEDS.items()):
        if f in feeds:
            f.stop()
            del FEEDS[key]


async def box_frames(hass: HomeAssistant, ch: int, start, end, box: list[float], width: int = 1920,
                     pictures: int = 6, gate: float = GATE) -> dict:
    """{"scores", "files", "times", "best"}: files empty when nothing in the box changed; best is the file
    where it changed most, for the phone's picture.
    start and end are the NVR's local wall clock, as datetimes without a zone."""
    host = get_host(hass, hass.config_entries.async_loaded_entries(DOMAIN)[0].entry_id)  # one NVR, as card_api
    parent = FRAME_DIR / f"ch{ch}"
    async with asyncio.timeout(TIMEOUT):
        await CUT_LOCK.acquire()
    try:
        sub = await download_cut(host.api.baichuan, host.api.uid, ch, "sub", start, end)
    finally:
        CUT_LOCK.release()
    scores = await hass.async_add_executor_job(_box_scores, sub, parent, box)
    if not moments(scores, gate):
        return {"scores": scores, "files": [], "times": [], "best": None}
    async with asyncio.timeout(TIMEOUT):
        await CUT_LOCK.acquire()
    try:
        main = await download_cut(host.api.baichuan, host.api.uid, ch, "main", start, end)
    finally:
        CUT_LOCK.release()
    files, times = await hass.async_add_executor_job(_keyframes, main, parent, width)
    kscores = await hass.async_add_executor_job(_keyframe_scores, files, box)
    pick_ = chosen_keyframes(kscores, pictures)
    best = max(pick_, key=lambda i: kscores[i]) if pick_ else None
    return {"scores": scores, "files": [files[i] for i in pick_], "times": [times[i] for i in pick_],
            "kscores": [kscores[i] for i in pick_], "best": files[best] if best is not None else None}


async def _async_box_frames(call: ServiceCall) -> ServiceResponse:
    if not call.hass.config_entries.async_loaded_entries(DOMAIN):
        raise HomeAssistantError("Reolink integration not loaded")
    start, end = (dt_util.as_local(call.data[k]).replace(tzinfo=None) for k in ("start", "end"))
    box = call.data["box"]
    if not (len(box) == 4 and 0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1):
        raise HomeAssistantError(f"box is [left, top, right, bottom], fractions from 0 to 1, not {box}")
    try:
        return await box_frames(call.hass, call.data["channel"], start, end, box, call.data["width"],
                                call.data["pictures"], call.data.get("gate", GATE))
    except (ReolinkError, LookupError, TimeoutError, OSError, ValueError, subprocess.CalledProcessError) as err:
        raise HomeAssistantError(f"box frames for ch {call.data['channel']} {start}..{end}: {err}") from err


def _seen(hass: HomeAssistant, entity_id: str, start, end) -> list[tuple[float, float]]:
    """Offsets from `start` while `entity_id` was on. Runs in the recorder's executor."""
    states = history.state_changes_during_period(hass, start, end, entity_id, no_attributes=True).get(entity_id, [])
    return windows([((s.last_changed - start).total_seconds(), s.state == "on") for s in states],
                   (end - start).total_seconds())


async def _async_save_keyframes(call: ServiceCall) -> ServiceResponse:
    hass = call.hass
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise HomeAssistantError("Reolink integration not loaded")
    host = get_host(hass, entries[0].entry_id)  # ponytail: one NVR, as in card_api
    ch = call.data["channel"]
    # NVR clock is HA's local wall clock (see card_api._local)
    start, end = (dt_util.as_local(call.data[k]).replace(tzinfo=None) for k in ("start", "end"))
    try:
        async with asyncio.timeout(TIMEOUT):  # only the wait: cancelling a cut mid-stream would desync the connection
            await CUT_LOCK.acquire()
        try:
            media = await download_cut(host.api.baichuan, host.api.uid, ch, "main", start, end)
        finally:
            CUT_LOCK.release()
        files, times = await hass.async_add_executor_job(_keyframes, media, FRAME_DIR / f"ch{ch}", call.data["width"])
    except (ReolinkError, LookupError, TimeoutError, OSError, subprocess.CalledProcessError) as err:
        raise HomeAssistantError(f"keyframes for ch {ch} {start}..{end}: {err}") from err
    if not (focus := call.data.get("focus")):
        return {"files": files}
    # ponytail: assumes the cut starts at `start`; the NVR may begin it up to a keyframe (~2s) earlier, inside PAD
    span = call.data["start"], call.data["end"]
    seen = await get_instance(hass).async_add_executor_job(_seen, hass, focus, *(dt_util.as_utc(t) for t in span))
    chosen = pick(times, seen, call.data["pictures"])
    return {"files": [files[i] for i in chosen], "seen": [list(w) for w in seen], "times": [times[i] for i in chosen]}


def async_setup_alert_frames(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN,
        "save_keyframes",
        _async_save_keyframes,
        schema=probatio.Schema({
            probatio.Required("channel"): cv.positive_int,
            probatio.Required("start"): cv.datetime,
            probatio.Required("end"): cv.datetime,
            probatio.Optional("width", default=1280): cv.positive_int,
            probatio.Optional("focus"): cv.entity_id,
            probatio.Optional("pictures", default=16): cv.positive_int,
        }),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        "box_frames",
        _async_box_frames,
        schema=probatio.Schema({
            probatio.Required("channel"): cv.positive_int,
            probatio.Required("start"): cv.datetime,
            probatio.Required("end"): cv.datetime,
            probatio.Required("box"): [probatio.Coerce(float)],
            probatio.Optional("width", default=1920): cv.positive_int,
            probatio.Optional("pictures", default=6): cv.positive_int,
            probatio.Optional("gate"): probatio.Coerce(float),
        }),
        supports_response=SupportsResponse.ONLY,
    )
