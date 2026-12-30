"""Described camera alerts: when a camera detects what someone pushes to their phone, send what it saw.

Not part of upstream HA: added by camera-card (#2). Who gets what is each person's pick in the card's
Settings (prefs.py, #34); how an alert is worded comes from its view, an entry in /config/camera_alerts.yaml
(see alerts/example.yaml, #35), read at startup. Each alert: watch the live picture for as long as the view
says (#38), add the seconds before it from memory (#67), have the describer word it (and tell Auto-Tune what it
saw), push to those phones unless it's sure nothing was there (#78), keep the words for the card. Detections that
follow within the house's cooldown are the same visit: no second alert (#65).
"""
import difflib
import re
from pathlib import Path

# HA is imported inside async_setup_pushes so the self-check at the bottom runs without it.

def script(settings: dict, name: str = "describe.py") -> str:
    """One of the describer's scripts: those shipped in describer/, beside the settings' `describer` if it names one."""
    return str(Path(settings.get("describer") or Path(__file__).parent / "describer" / "describe.py").with_name(name))


KINDS = {  # push kind -> (the binary sensor's key in this integration, the trigger the describer is told)
    "person": ("person", "Person"),
    "vehicle": ("vehicle", "Vehicle"),
    "animal": ("pet", "Animal"),  # the "pet" and "animal" sensors share this key
    "visitor": ("visitor", "Visitor"),
    "motion": ("motion", "Motion"),
}
# Seconds of live picture to look at before alerting, when a view's `watch` doesn't say: the bell and
# motion at once, a car long enough to see it move
WATCH = {"person": 5, "vehicle": 10, "animal": 5, "visitor": 0, "motion": 0}
CAPTION = dict.fromkeys(KINDS, 15)  # seconds of a recording to caption it from, when `captions` doesn't say
MAX_SECONDS = 180
MAX_FRAMES = 8
LATE = 4  # seconds past the watch a picture may still arrive: the camera takes ~2.4 s to hand one over
PRE = 6  # seconds looked at before a detection: the NVR's recordings start ~8 before (#45), and quick people are gone 1-4 before (#67)
LEAD, OVERLAP = 7, 2  # pictures of those seconds and the next 2: the first live one arrives ~2.4 s after the detection
LAG = 22  # seconds the NVR's recording runs behind live (~20, measured 2026-12-03)
TRIES = 7  # 10s apart: a recording that just began wasn't listed until ~75s after the detection (2026-12-03)
SETTLE = 3  # seconds a box stays still after it changed before it's asked about: the hand is gone  # pictures from a watch, all in one call
LOOKS = ("describe", "plain")
# What the card's Describing tab (#46) changes: top-level lines, so the rest of the file stays as written.
# cooldown: quiet seconds before a camera's next detection of a kind is a new visit (#65)
HOUSE = {"describing": True, "daily_limit": 500, "cooldown": 60, "price_per_million": 0.10}
# Each of prefs.LEVELS as iOS takes it: normal obeys mute and Focus, urgent only mute, critical neither (#59)
IOS = {"quiet": {"interruption-level": "passive", "sound": "none"}, "normal": {"interruption-level": "active"},
       "urgent": {"interruption-level": "time-sensitive"},
       "critical": {"interruption-level": "critical", "sound": {"name": "default", "critical": 1, "volume": 1.0}}}
DESCRIBE_TIMEOUT = 60
PICTURES = "alert-pictures"  # under the config folder, served only to those logged in (#58): not www/
FRAMES = "camera-alert-frames"  # under the config folder: a view's pictures from its latest watch, or watches side by side
KEEP_PICTURES = 2 * 86400
FLIP = 60  # seconds either side: a motion this near the camera turning day or night is likely that (#63)
VIEW_CARD = {"visitor": "doorbell"}  # a view's kind -> the card's


# Every setting a view and its events can have: Save refuses others, so add new ones here (#56)
VIEW_KEYS = ("camera", "channel", "name", "title", "watch", "captions", "look", "box", "ask_box", "events", "ask", "priority", "cooldown",
             "push", "scene", "actions_list", "tally", "max_actions", "action_min", "animals_list", "vehicles_list",
             "vehicle_actions_list", "car_names", "door_check", "fallback", "state", "every_motion", "model")
EVENT_KEYS = ("name", "ask", "sure", "emoji", "from", "silence")


def unknown(where: str, cfg: dict, known: tuple, errors: list[str]) -> None:
    for k in cfg:
        if k not in known:
            near = difflib.get_close_matches(str(k), known, 1)
            hint = ("it goes on an event, as in {name: ..., emoji: ...}" if k == "emoji"
                    else f"did you mean {near[0]}?" if near else "not a setting here")
            errors.append(f"{where}: {k}: {hint}")


def section(settings: dict) -> dict:
    """The views by name. COMPAT: remove `cameras:` after 2027-01-03 (their name before #38)."""
    s = settings or {}
    return s.get("views") or s.get("cameras") or {}


def channel_of(cfg: dict, names: dict | None) -> int | None:
    """A view's NVR channel: its `camera`, by name (names: lower-cased NVR name -> channel) or number."""
    cam = cfg.get("camera", cfg.get("channel"))  # COMPAT: remove channel after 2027-01-03 (before #38)
    if isinstance(cam, int) and not isinstance(cam, bool):
        return cam
    return (names or {}).get(cam.strip().lower()) if isinstance(cam, str) else None


def _seconds(value, default: dict, key: str, what: str, errors: list) -> dict | None:
    """{kind: seconds} from a list of kinds (their defaults) or a mapping; None when not given."""
    if value is None:
        return None
    if isinstance(value, dict):
        items = value.items()
    elif isinstance(value, list):
        items = ((k, None) for k in value)
    else:
        errors.append(f"{key}: {what} is a list of kinds, or kind: seconds")
        return {}
    out = {}
    for k, sec in items:
        k = str(k).lower()
        if k not in KINDS:
            errors.append(f"{key}: {what} can't have {k}: choose from {', '.join(KINDS)}")
            continue
        if sec is None:
            sec = default[k]
        elif isinstance(sec, bool) or not isinstance(sec, int) or not 0 <= sec <= MAX_SECONDS:
            errors.append(f"{key}: {what}: {k} needs whole seconds from 0 to {MAX_SECONDS}")
            sec = default[k]
        out[k] = sec
    return out


def _before_38(cfg: dict) -> tuple[dict | None, dict, dict]:
    """COMPAT: remove after 2027-01-03. (watch, captions, default seconds) from an entry under `cameras:`."""
    secs = int(cfg.get("clip_seconds", 15))
    wait = {k: 0 if cfg.get("clip") is False else secs if k == "vehicle" else min(secs, 15) for k in KINDS}
    listed = [str(k).lower() for k in cfg.get("kinds") or []]
    d = cfg.get("describe")
    if isinstance(d, str):  # the levels `describe` took before it was a list
        d = {"event": ["person", "vehicle", "animal", "visitor"], "motion": list(KINDS)}.get(d, [])
    caps = {str(k).lower(): secs for k in d or [] if str(k).lower() in KINDS}
    return ({k: wait[k] for k in KINDS if k in listed} if listed else None), caps, wait


def views(settings: dict, names: dict | None = None, able: dict | None = None) -> tuple[list[dict], list[str]]:
    """Each view: its camera's channel, what it alerts on and how long it watches each, what it captions.

    Each kind on a camera is one view's, apart from boxed views (#39), which share theirs. A view without
    `watch` takes whatever its camera's other views don't. names: lower-cased NVR camera name -> channel, for views that name their camera. able: channel -> the
    kinds its camera detects (detects()); without it, every camera is taken to detect every kind."""
    settings = settings or {}
    old = "views" not in settings and bool(settings.get("cameras"))
    out, errors, owner = [], [], {}  # (channel, kind) -> the view that watches it
    if old:
        errors.append("cameras: is how views were written before camera-card#38: see its alerts/example.yaml")
    for key, cfg in section(settings).items():
        cfg = cfg or {}
        if not old:
            unknown(key, cfg, VIEW_KEYS, errors)
            if "box" not in cfg and ("ask" in cfg or "ask_box" in cfg):
                errors.append(f"{key}: ask and ask_box only work on a view with a box")
        if "push" in cfg:  # COMPAT: remove after 2027-01-02 (push lists, before each person picked in Settings)
            errors.append(f"{key}: push does nothing now: each person picks what reaches their phone in the card's Settings")
        ch = channel_of(cfg, names)
        if ch is None:
            if "camera" in cfg:
                errors.append(f"{key}: no camera called {cfg['camera']}" + (f" (the NVR has {', '.join(sorted(names))})" if names else ""))
            continue
        if old:
            watch, captions, default = _before_38(cfg)
        else:
            watch = _seconds(cfg.get("watch"), WATCH, key, "watch", errors)
            captions, default = _seconds(cfg.get("captions"), CAPTION, key, "captions", errors) or {}, WATCH
        look = cfg.get("look", "describe")
        if look not in LOOKS:
            errors.append(f"{key}: look is {' or '.join(LOOKS)}, not {look}")
            look = "describe"
        box = cfg.get("box")
        if box is not None:
            if not (isinstance(box, list) and len(box) == 4 and all(isinstance(x, (int, float)) for x in box)
                    and 0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1):
                errors.append(f"{key}: box is [left, top, right, bottom], fractions from 0 to 1, not {box}")
                continue
            ab = cfg.get("ask_box")
            if ab is not None and not (isinstance(ab, list) and len(ab) == 4 and all(isinstance(x, (int, float)) for x in ab)
                                       and 0 <= ab[0] < ab[2] <= 1 and 0 <= ab[1] < ab[3] <= 1):
                errors.append(f"{key}: ask_box is [left, top, right, bottom], fractions from 0 to 1, not {ab}")
            title = cfg.get("name") or cfg.get("title") or key.replace("_", " ").capitalize()
            events = box_events(key, cfg, title, errors)
            if not events:
                errors.append(f"{key}: a box needs events: what people can pick, each with a name and maybe a question")
                continue
            if watch is None:
                errors.append(f"{key}: a box needs watch: what it alerts on")
                continue
        if "cooldown" in cfg:  # COMPAT: remove after 2027-01-17 (each view's own, before #65); unknown() then says it
            errors.append(f"{key}: cooldown is one setting for the whole house now, at the top of the file")
        if "priority" in cfg:  # COMPAT: remove after 2027-01-29 (each view's own, before #59); unknown() then says it
            errors.append(f"{key}: priority does nothing now: each person picks how loud their alerts are in the card's Settings")
        e = {"key": key, "channel": ch, "look": look, "watch": {}, "captions": captions if look == "describe" else {},
              "title": cfg.get("name") or cfg.get("title") or key.replace("_", " ").capitalize()}
        if box is not None:
            e |= {"box": box, "events": events, "captions": {}}  # the camera's own view captions
            if any("from" in v for v in events):
                errors.append(f"{key}: from is for a view without a box: a box's events come from what it watches")
            if any(v.get("silence") for v in events):
                errors.append(f"{key}: silence is for a view without a box: it takes a detection out of its kind")
        elif "events" in cfg and not old:
            e["events"] = box_events(key, cfg, e["title"], errors)
        for k, sec in (watch or {}).items():
            if able is not None and k not in able.get(ch, ()):
                errors.append(f"{key}: its camera can't detect {k}")
            elif box is None and (ch, k) in owner:
                errors.append(f"{key}: {k} on its camera is already {owner[ch, k]}'s")
            else:
                if box is None:
                    owner[ch, k] = key
                e["watch"][k] = sec
        out.append((e, watch is None, default))
    rest: dict[int, str] = {}
    for e, takes_rest, default in out:
        if takes_rest:
            if e["channel"] in rest:
                errors.append(f"{e['key']}: say what it watches: {rest[e['channel']]} already takes what its camera's other views don't")
                continue
            rest[e["channel"]] = e["key"]
            e["watch"] = {k: default[k] for k in KINDS if (e["channel"], k) not in owner
                          and (able is None or k in able.get(e["channel"], ()))}
    found = [e for e, _, _ in out]
    for e in found:
        e["watch"] = {k: e["watch"][k] for k in KINDS if k in e["watch"]}
        e["kinds"] = list(e["watch"])
        if (section(settings).get(e["key"]) or {}).get("every_motion"):  # #63: the AI looks at every motion, not the camera's tags
            if "box" in e or e["watch"].get("motion", 0) < 2:
                errors.append(f"{e['key']}: every_motion needs a whole camera that watches motion for 2 seconds or more")
            else:
                e["every_motion"] = True
        if off := [k for k in e["captions"] if k not in e["kinds"]]:
            errors.append(f"{e['key']}: captions {', '.join(off)}, which it doesn't watch")
        if "box" not in e and "events" in e:  # its own kinds (#44), each asked of the model when its detection comes
            bad = [v for v in e["events"] if v.get("from") not in e["kinds"] or not v["ask"]]
            for v in bad:
                errors.append(f"{e['key']}: event {v['key']} needs from (one of {', '.join(e['kinds'])}) and an ask")
            e["events"] = [v for v in e["events"] if v not in bad]
    return found, errors


EVENT_KEY = re.compile(r"[a-z0-9_]{1,30}")
EMOJI_MAX = 8  # code points: a family or flag emoji is several


def box_events(key: str, cfg: dict, title: str, errors: list[str]) -> list[dict]:
    """A view's events (#47, #44), in the order written: each {key, id, name, ask, emoji?, from?}; ask None is free.
    A boxed view's come from its box changing; another's from its camera's detection `from`."""
    raw = cfg.get("events")
    if raw is None:  # COMPAT: a lone `ask`, one event named for the view, until 2027-01-04
        ask = str(cfg.get("ask") or "").strip()
        return [{"key": "yes", "id": f"{key}.yes", "name": title, "ask": ask}] if ask else []
    if not isinstance(raw, dict):
        errors.append(f"{key}: events are {{event: {{name, ask}}}}")
        return []
    out = []
    for k, ev in raw.items():
        ev = ev or {}
        if not EVENT_KEY.fullmatch(str(k)):
            errors.append(f"{key}: event {k}: name it with lower-case letters, digits and _")
        elif not isinstance(ev, dict) or not str(ev.get("name") or "").strip():
            errors.append(f"{key}: event {k} needs a name, as people will pick it")
        else:
            unknown(f"{key}: event {k}", ev, EVENT_KEYS, errors)
            asks, sure = ev.get("ask") or [], ev.get("sure")
            ask = " And: ".join(str(q).strip() for q in (asks if isinstance(asks, list) else [asks]))
            if "box" not in cfg and (isinstance(asks, list) and asks or sure is not None):
                errors.append(f"{key}: event {k}: several questions, and its own sure, are for a view with a box")
            if sure is not None and not (isinstance(sure, (int, float)) and 0 < sure <= 1):
                errors.append(f"{key}: event {k}: sure is how likely a yes must be, from 0 to 1, not {sure}")
            emoji = str(ev.get("emoji") or "").strip()
            src = {"from": str(ev["from"]).strip().lower()} if ev.get("from") else {}
            if len(emoji) > EMOJI_MAX:
                errors.append(f"{key}: event {k}: emoji is one emoji, not {emoji}")
                emoji = ""
            out.append({"key": str(k), "id": f"{key}.{k}", "name": str(ev["name"]).strip(), "ask": ask or None}
                       | ({"emoji": emoji} if emoji else {}) | src | ({"silence": True} if ev.get("silence") else {}))
    return out


def event_labels(wanted: list[dict], chance: dict, t: dict) -> list[tuple[dict, str]]:
    """(event, what its push says) for each the model said yes to: "Rat", or "Maybe a rat" when it's less sure (#44).
    One people silence (a bug) needs a sure yes: a maybe stays its kind, so a real animal isn't lost."""
    out = []
    for v in wanted:
        p = chance.get(v["key"])
        if p is None:
            continue
        if p >= t.get("sure", 0.5):
            out.append((v, v["name"]))
        elif p >= t.get("maybe", 0.3) and not v.get("silence"):
            name = v["name"][:1].lower() + v["name"][1:]
            out.append((v, f"Maybe {'an' if name[:1] in 'aeiou' else 'a'} {name}"))
    return out


def route(found: list[dict], ch: int, kind: str) -> dict | None:
    """The view a detection belongs to: never a boxed one, which only alerts when its question says yes."""
    return next((e for e in found if e["channel"] == ch and kind in e["kinds"] and "box" not in e), None)


def frame_times(seconds: int) -> list[float]:
    """When to take each picture of a watch, in seconds after the detection: one at once for 0."""
    if not seconds:
        return [0.0]
    return [round(seconds * i / (MAX_FRAMES - 1), 2) for i in range(MAX_FRAMES)]


def said(out: dict | None, title: str) -> str:
    """The alert's words from the describer's JSON; the last resort is for the describer itself failing."""
    text = ((out or {}).get("text") or "").strip()
    return text or f"{title} camera alert."


def verdict_data(channel: int, trigger: str, out: dict | None) -> dict:
    seen = (out or {}).get("seen") or {}
    return {"channel": channel, "trigger": trigger} | {k: seen.get(k) or "" for k in ("person", "vehicle", "animal")}


def app_notification(e: dict, text: str, image: str | None, page: str | None, level: str) -> dict:
    """The same alert for the Home Assistant app (#33): picture, a tap opens the live view, as loud as its owner says."""
    data: dict = {}
    if image:
        data["image"] = image
    if page:
        data |= {"url": page, "clickAction": page}  # iOS reads url, Android clickAction
    data["push"] = IOS[level]
    return {"title": e["title"], "message": text, "data": data}


KIND_OF = {trigger: kind for kind, (_, trigger) in KINDS.items()}


class Visits:
    """One visit, one alert (#65): a detection within `lull` seconds of the last on its clock is part of that visit.

    A clock is a view and a kind, or a whole every_motion view. One opens at an alert; each detection then keeps it open."""

    def __init__(self, lull: float) -> None:
        self.lull = lull
        self._last: dict[tuple[str, str], float] = {}
        self._began: dict[tuple[str, str], float] = {}

    def same(self, clock: tuple[str, str], t: float) -> bool:
        last = self._last.get(clock)
        if last is None or t - last >= self.lull:
            return False
        self._last[clock] = max(last, t)
        return True

    def begin(self, clock: tuple[str, str], t: float) -> None:
        self._last[clock] = max(self._last.get(clock, t), t)
        self._began[clock] = t

    def forget(self, view: str, since: float) -> None:
        """Close the view's visits begun at `since` or later: nothing was there, so the next detection is news (#78)."""
        for clock in [c for c, t in self._began.items() if c[0] == view and t >= since]:
            del self._began[clock], self._last[clock]


def detects(api) -> dict[int, set[str]]:
    """Channel -> the kinds its camera detects, as binary_sensor decides which sensors it has."""
    from reolink_aio.api import PERSON_DETECTION_TYPE, PET_DETECTION_TYPE, VEHICLE_DETECTION_TYPE

    ai = {"person": PERSON_DETECTION_TYPE, "vehicle": VEHICLE_DETECTION_TYPE, "animal": PET_DETECTION_TYPE}
    return {ch: {k for k, t in ai.items() if api.ai_supported(ch, t)} | {"motion"} | ({"visitor"} if api.is_doorbell(ch) else set())
            for ch in api.channels}


def camera_names(api) -> dict[str, int]:
    """Lower-cased NVR camera name -> channel, as views name their camera."""
    return {str(api.camera_name(ch)).strip().lower(): ch for ch in api.channels}


def unique_ids(host, ch: int, key: str) -> list[str]:
    """What this integration names a channel's entity, as entity.ReolinkChannelCoordinatorEntity does."""
    ids = [f"{host.unique_id}_{ch}_{key}"]
    if host.api.is_nvr and host.api.supported(ch, "UID"):
        ids.insert(0, f"{host.unique_id}_{host.api.camera_uid(ch)}_{key}")
    return ids


def async_setup_pushes(hass, config_entry) -> None:
    import asyncio
    import json
    import logging
    import sys
    import time
    from contextlib import contextmanager

    import yaml

    from homeassistant.core import callback
    from homeassistant.helpers import entity_registry as er
    from homeassistant.helpers.event import async_track_state_change_event

    from datetime import timedelta

    from homeassistant.util import dt as dt_util

    from .const import DOMAIN
    from . import alert_frames, media_source, prefs  # modules, not functions: the test swaps in its own
    from .tuning import SETTINGS_FILE

    log = logging.getLogger(__name__)
    path = hass.config.path(SETTINGS_FILE)
    pace = prefs.Pace()
    # One alert per view at a time; triggers meanwhile are the same moment, dropped. Only a ring starts another beside it (#79).
    busy: dict[str, list[int]] = {}  # view -> its alerts under way, numbered so each has pictures of its own
    missed: dict[str, tuple] = {}  # view -> the latest detection dropped while it was busy: (trigger, at, camera)
    visits = Visits(HOUSE["cooldown"])
    hosts: dict = {}  # the NVR, once set up
    day_night: dict[int, str] = {}  # channel -> its day/night sensor

    def _read() -> dict:
        try:
            with open(path) as f:
                return yaml.safe_load(f) or {}
        except FileNotFoundError:
            return {}

    async def _describe(describer: str, e: dict, trigger: str, files: list[str], events=()) -> dict | None:
        ask = [f"--events={','.join(events)}"] if events else []
        return await _script(e, describer, "--json", *ask, path, e["key"], trigger, *files)

    async def _script(e: dict, script: str, *args: str) -> dict | None:
        """A script's JSON answer, or None (logged) if it fails or is slow."""
        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable, script, *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        except OSError as err:
            log.warning("Alert %s: can't run %s: %s", e["key"], script, err)
            return None
        try:
            async with asyncio.timeout(DESCRIBE_TIMEOUT):
                stdout, stderr = await proc.communicate()
        except TimeoutError:
            proc.kill()
            await proc.wait()
            log.warning("Alert %s: %s took over %ss", e["key"], Path(script).name, DESCRIBE_TIMEOUT)
            return None
        if stderr.strip():
            log.info("Alert %s answers:\n%s", e["key"], stderr.decode(errors="replace").rstrip())
        if proc.returncode != 0:
            log.warning("Alert %s: %s exited %s", e["key"], Path(script).name, proc.returncode)
            return None
        try:
            return json.loads(stdout)
        except ValueError:
            return None

    async def _service(domain: str, name: str, data: dict, response: bool = False):
        """The response (True without one), or None when the call fails: each step is best effort."""
        try:
            got = await hass.services.async_call(domain, name, data, blocking=True, return_response=response)
        except Exception as err:  # noqa: BLE001
            log.info("%s.%s failed: %s", domain, name, err)
            return None
        return got if response else True

    async def _watch(e: dict, seconds: int) -> list[str]:
        """Pictures from the live stream over `seconds`: they never wait on the NVR having recorded (#38).
        Each is asked for on time without waiting for the last, and the watch ends on time: one taken in
        turn ran a 5 s watch to 17 s (seen 2026-12-03)."""
        folder = Path(hass.config.path(FRAMES, e.get("folder", e["key"])))
        loop = asyncio.get_running_loop()
        start = loop.time()

        async def picture(i: int, t: float) -> str | None:
            await asyncio.sleep(max(0, start + t - loop.time()))
            try:
                image = await hosts["host"].api.get_snapshot(e["channel"], "main")
            except Exception as err:  # noqa: BLE001 - fewer pictures beat none
                log.warning("Alert %s: no picture %s from the camera: %s", e["key"], i, err)
                return None
            if not image:
                return None
            await hass.async_add_executor_job(_write, str(folder / f"{i}.jpg"), image)
            return str(folder / f"{i}.jpg")

        tasks = [asyncio.create_task(picture(i, t)) for i, t in enumerate(frame_times(seconds))]
        done, late = await asyncio.wait(tasks, timeout=seconds + LATE)
        for t in late:
            t.cancel()
        if late:
            log.info("Alert %s: %s of %s pictures came too late to use", e["key"], len(late), len(tasks))
        return [f for t in tasks if t in done and (f := t.result())]

    async def _before(e: dict, seconds: int, at) -> list[str]:
        """The seconds around the detection, from the camera's last minute in memory: someone quick is gone by the
        first live picture (#67). Empty if it isn't held or takes longer than the watch: the live ones must do."""
        end = at.timestamp() + min(seconds, OVERLAP)
        try:
            async with asyncio.timeout(seconds + LATE):
                await asyncio.sleep(max(0, end + 1 - time.time()))  # a second for the last packets to arrive
                return await hass.async_add_executor_job(alert_frames.held_frames, e["channel"], at.timestamp() - PRE, end, LEAD)
        except Exception as err:  # noqa: BLE001 - fewer pictures beat none
            log.warning("Alert %s: no pictures from before the detection: %r", e["key"], err)
            return []

    async def _held(e: dict, kind: str, at) -> dict | None:
        """A box's moments of change from the camera's last minute in memory, asked once the box has
        settled or the watch is over. None when the feed doesn't hold the moment: then the recording."""
        feed, t0 = alert_frames.FEEDS.get(e["channel"]), at.timestamp() - PRE
        if not feed or not feed.covers(t0):
            return None
        end = at.timestamp() + max(e["watch"].get(kind, 0), 2)
        parent = alert_frames.FRAME_DIR / f"ch{e['channel']}"
        while True:
            t1 = min(time.time() - 1, end)  # a second for the last packets to arrive
            got = await hass.async_add_executor_job(alert_frames.held_box, feed, t0, t1, e["box"], parent, 1920, 0)
            if got is None:
                return None
            hits = [i for i, sc in enumerate(got["scores"]) if sc >= alert_frames.GATE]
            if t1 >= end or (hits and t1 - (t0 + hits[-1] / alert_frames.FPS) >= SETTLE):
                break
            await asyncio.sleep(1)
        got = await hass.async_add_executor_job(alert_frames.held_box, feed, t0, t1, e["box"], parent)
        log.info("Alert %s: looked in the camera's last minute, %.0fs after the detection%s", e["key"],
                 time.time() - at.timestamp(), f"; pictures in {Path(got['files'][0]).parent}" if got and got["files"] else "")
        return got

    async def _recorded(e: dict, kind: str, at) -> dict | None:
        """A box's moments of change, from memory or else the recording (#45): both hold the seconds before
        the detection, which live pictures never do. None, logged, when nothing in it changed or none answer."""
        if (got := await _held(e, kind, at)) is None:
            got = await _from_nvr(e, kind, at)
        if got is None:
            return None
        if not got["files"]:
            log.info("Alert %s: nothing changed in its box (at most %.0f%%)", e["key"], 100 * max(got["scores"], default=0))
        return got

    async def _from_nvr(e: dict, kind: str, at) -> dict | None:
        watch = max(e["watch"].get(kind, 0), 2)
        await asyncio.sleep(max(0, (at - dt_util.utcnow()).total_seconds() + watch + LAG))
        start = dt_util.as_local(at).replace(tzinfo=None) - timedelta(seconds=PRE)
        end = start + timedelta(seconds=PRE + watch)
        for attempt in range(TRIES):
            try:
                got = await alert_frames.box_frames(hass, e["channel"], start, end, e["box"])
                break
            except Exception as err:  # noqa: BLE001 - the recording may not have caught up yet
                if attempt == TRIES - 1:
                    log.warning("Alert %s: no recording to look in: %s", e["key"], err)
                    return None
                await asyncio.sleep(10)
        return got

    async def _send(settings, e, trigger, at, camera, targets, text, snapshot) -> None:
        dash = settings.get("dashboard")
        page = f"/{dash.strip('/')}?live={camera}&at={int(at.timestamp())}" if dash and camera else None
        image = None
        if snapshot:
            name = picture_name(e["key"], at.timestamp())
            try:
                await hass.async_add_executor_job(keep_picture, snapshot, Path(hass.config.path(PICTURES)), name)
                image = f"/api/reolink/alert-picture/{name}"
            except OSError as err:
                log.warning("Alert %s: no picture for the app: %s", e["key"], err)
        for svc, level in targets.items():
            sent = await _service("notify", svc, app_notification(e, text, image, page, level))
            log.info("Alert %s (%s) %s notify.%s, %s", e["key"], trigger, "sent through" if sent else "NOT sent through", svc, level)
        config_entry.async_create_background_task(
            hass, media_source.async_list_soon(hass, config_entry.entry_id, e["channel"], at), "reolink alert recording")

    async def _box_alert(settings: dict, e: dict, trigger: str, at, camera: str | None, who_by: dict,
                         wanted: set[str]) -> None:
        """A boxed view's events (#47): free ones happen when its box changed; the rest are asked, in one paid call.
        Kept on the moment for the feed; each person is pushed the first event they pick, asked ones first."""
        why = {"view": e["key"], "kind": prefs.CARD_KIND[trigger]}

        async def _why(**more) -> None:  # what the box saw, or didn't, and who it alerted (#24)
            await _service(DOMAIN, "keep_description", {"channel": e["channel"], "time": at.isoformat(), "text": "", "why": why | more})

        if not (got := await _recorded(e, KIND_OF[trigger], at)):
            return await _why(box="no_footage")
        if not got["files"]:
            return await _why(box="unchanged")
        happened = [v for v in e["events"] if v["ask"] is None and v["id"] in wanted]
        asks = [v for v in e["events"] if v["ask"] and v["id"] in wanted]
        asked = None
        if asks and settings.get("describing") is False:  # only a paid look can answer them
            log.info("Alert %s (%s): not asked, describing is off", e["key"], trigger)
            asked = "off"
        elif asks:
            out = await _script(e, script(settings, "box.py"), path, e["key"], *got["files"])
            asked = "asked" if out is not None else "failed"
            yes = (out or {}).get("yes") or {}
            log.info("Alert %s (%s): asked, %s", e["key"], trigger, (out or {}).get("p"))
            happened = [v for v in asks if yes.get(v["key"]) is True] + happened
        box = {"box": "changed", "asked": asked, "checked": [v["id"] for v in asks]}
        if not happened:
            log.info("Alert %s (%s): none of its events", e["key"], trigger)
            return await _why(**box)
        visits.begin((e["key"], trigger), time.time())  # its visit opens at an event, not at the first passer-by
        taken: set[str] = set()
        alerted: set[str] = set()
        for v in happened:
            who = {u: g for u, g in who_by.get(v["id"], {}).items() if u not in taken}
            taken |= set(who)
            if who and (targets := prefs.phones(hass, got_it := pace.take(who))):
                alerted |= set(got_it)
                log.info("Alert %s (%s): %s", e["key"], trigger, v["name"])
                await _send(settings, e, trigger, at, camera, targets, v["name"], got["best"])
        for v in happened:
            await _service(DOMAIN, "keep_description", {"channel": e["channel"], "time": at.isoformat(), "text": "", "event": v["id"]})
        await _why(**box, to=await prefs.async_names(hass, alerted))

    @contextmanager
    def _looking(e: dict):
        """Marks a view busy for one alert; gives the view with a folder no other alert under way is using."""
        going = busy.setdefault(e["key"], [])
        n = next(i for i in range(len(going) + 1) if i not in going)
        going.append(n)
        try:
            yield e | {"folder": f"{e['key']}-{n}"} if n else e
        finally:
            going.remove(n)

    async def _run_box(settings: dict, e: dict, trigger: str, at, camera: str | None) -> None:
        """Look in the box when anyone picks one of its events, to push or to see in their feed."""
        try:
            who_by = {v["id"]: await prefs.async_pushers(hass, e, v["id"], at) for v in e["events"]}
            shown = await prefs.async_shown(hass, e)
        except Exception as err:  # noqa: BLE001
            log.warning("Alert %s: couldn't tell who picks its events: %s", e["key"], err)
            return
        wanted = {i for i, who in who_by.items() if who} | (shown & set(who_by))
        if not wanted:
            return
        for who in who_by.values():
            if who:
                pace.heard(who, time.time())
        if busy.get(e["key"]) or visits.same((e["key"], trigger), at.timestamp()):
            return
        with _looking(e):
            await _box_alert(settings, e, trigger, at, camera, who_by, wanted)

    async def _alert(settings: dict, e: dict, trigger: str, at, camera: str | None, who: dict,
                     wanted: list | None = None, who_by: dict | None = None, who_saw: dict | None = None, hush: dict | None = None,
                     ears: tuple = ()) -> bool:
        """Describe and push a detection; `wanted` are the view's own events (#44) someone picked, asked in the same call.
        who_saw (every_motion, #63): who picks each card kind; those pushed are picked by what the AI saw.
        hush: event id -> {user: groups} that silence it; a sure yes takes it out of those groups' push.
        ears: who this detection keeps in a burst, sent or not, unless they silence it as a false alarm (#78).
        Returns whether anyone does."""
        kind, wanted, who_by, hush = KIND_OF[trigger], wanted or [], who_by or {}, hush or {}
        # motion is described only where every motion is looked at (#63): elsewhere it is mostly noise (owner, 2026-12-02)
        plain = (trigger == "Motion" and not who_saw) or e["look"] == "plain" or settings.get("describing") is False
        if who_saw is not None and plain:
            who = who_saw.get(prefs.CARD_KIND[trigger], {})
        if seconds := 0 if plain else e["watch"].get(kind, 0):
            frames, before = await asyncio.gather(_watch(e, seconds), _before(e, seconds, at))
        else:  # the bell, plain motion: at once
            frames, before = await _watch(e, 0), []
        snapshot = (frames or before[-1:] or [None])[0]
        files = [] if plain else before + frames
        describer = script(settings)
        # With no files (plain, or the camera not answering) this still runs, and words it without the model.
        out = await _describe(describer, e, trigger, files, [v["key"] for v in wanted] if files else ())
        text = said(out, e["title"])
        saw = [k for k in ("person", "vehicle", "animal") if ((out or {}).get("seen") or {}).get(k) == "yes"]
        happened = event_labels(wanted, (out or {}).get("events") or {}, settings.get("thresholds") or {}) if files else []
        silenced = [v for v, _ in happened if v["id"] in hush]

        def unheard(w: dict, k: str) -> dict:  # a bug silences its kind (animal) only, not a person seen with it
            for v in silenced:
                w = prefs.unsilenced(w, hush[v["id"]]) if VIEW_CARD.get(v["from"], v["from"]) == k else w
            return w

        heard = who
        if who_saw is not None and not plain:  # what the AI saw, else what set the camera off
            heard, who = {}, {}
            own = [prefs.CARD_KIND[trigger]]
            for k in own + saw if trigger == "Visitor" else saw or own:  # a ring is one, whoever it sees (#79)
                for w, into in ((who_saw.get(k, {}), heard), (unheard(who_saw.get(k, {}), k), who)):
                    for u, g in w.items():  # a group that picks both counts one alert towards its burst
                        into[u] = into.get(u, []) + [x for x in g if x not in into.get(u, [])]
        else:
            who = unheard(who, prefs.CARD_KIND[trigger])
        # Unseen motion has nothing to judge, and one picture can't show a car moving (the street's questions
        # ask that): a verdict on either would count a real one as a false alarm (seen 2026-12-03).
        if not (plain or (trigger == "Vehicle" and len(files) < 2)):
            data = verdict_data(e["channel"], trigger, out)
            if trigger == "Motion":  # a light going off as someone leaves switches after the motion (seen 2026-12-12)
                config_entry.async_create_background_task(hass, _late_verdict(e["channel"], at, data), "reolink motion verdict")
            else:
                await _service(DOMAIN, "tuning_verdict", data, response=True)
        # Those not pushed what the AI is sure was nothing (#78). A ring always comes through.
        quiet, falsely, forgot = {}, False, False
        if (out or {}).get("nothing") is True and trigger != "Visitor" and not happened:
            quiet = await _no_false_alarms(e)
            if forgot := any(prefs.unsilenced(w, quiet) != w for w in ears):
                visits.forget(e["key"], at.timestamp())  # so it can't hold back someone real a moment later
        for w in ears:
            pace.heard(prefs.unsilenced(w, quiet), time.time())
        taken, to, sent = set(), set(), False
        for v, label in happened:  # each person gets the first of theirs: an event they picked before the kind
            mine = {u: g for u, g in who_by.get(v["id"], {}).items() if u not in taken}
            taken |= set(mine)
            if mine and (targets := prefs.phones(hass, got := pace.take(mine))):
                to |= set(got)
                log.info("Alert %s (%s): %s", e["key"], trigger, label)
                await _send(settings, e, trigger, at, camera, targets, f"{label}. {text}", snapshot)
                sent = True
        rest = {u: g for u, g in who.items() if u not in taken}
        if quiet:
            rest, told = prefs.unsilenced(rest, quiet), rest
            falsely = bool(told) and not rest
            log.info("Alert %s (%s): the AI is sure nothing was there%s", e["key"], trigger, ", not pushed" if falsely else "")
        got = pace.take(rest)
        targets = prefs.phones(hass, got)
        if rest and not targets:
            log.info("Alert %s (%s): not pushed, everyone's quiet in this burst: %s", e["key"], trigger, text)
        if targets:
            to |= set(got)
            log.info("Alert %s (%s): %s", e["key"], trigger, text)
            await _send(settings, e, trigger, at, camera, targets, text, snapshot)
            sent = True
        for v, _ in happened:
            await _service(DOMAIN, "keep_description", {"channel": e["channel"], "time": at.isoformat(), "text": "", "event": v["id"]})
        # After the push, so it never delays it: the card shows the same words on this recording, and why (#24).
        look = ("motion" if trigger == "Motion" and who_saw is None else "plain" if e["look"] == "plain" else "off" if settings.get("describing") is False
                else (out or {}).get("how", "described" if out else "failed"))
        pushed = rest or any(who_by.get(v["id"]) for v, _ in happened)
        why = {"view": e["key"], "kind": prefs.CARD_KIND[trigger], "look": look, "to": await prefs.async_names(hass, to),
               "alert": "sent" if sent else "burst" if pushed else "nothing" if falsely else "silenced" if heard and not who
               else await prefs.async_quiet(hass, e, prefs.CARD_KIND[trigger])}
        if silenced:
            why["silenced"] = [v["id"] for v in silenced]
        if wanted:
            why["checked"] = [v["id"] for v in wanted]
        if who_saw is not None and not plain:
            why["saw"] = saw  # the card files the clip under these (#63)
        await _service(DOMAIN, "keep_description", {"channel": e["channel"], "time": at.isoformat(), "text": text, "why": why})
        return forgot

    async def _no_false_alarms(e: dict) -> dict:
        try:
            return await prefs.async_no_false_alarms(hass)
        except Exception as err:  # noqa: BLE001 - pushed rather than lost
            log.warning("Alert %s: couldn't tell who silences false alarms: %s", e["key"], err)
            return {}

    def _same_visit(e: dict, trigger: str, clock: tuple[str, str], at) -> bool:
        """Part of the visit its last alert told of (#65): no alert. Otherwise this one opens a visit."""
        if trigger == "Visitor":  # every ring is someone at the door now
            return False
        if visits.same(clock, at.timestamp()):
            log.info("Alert %s (%s): the same visit as its last alert", e["key"], trigger)
            return True
        visits.begin(clock, at.timestamp())
        return False

    async def _look(settings: dict, e: dict, trigger: str, at, *args, **kwargs) -> None:
        later = None
        try:
            with _looking(e) as own:
                silenced = await _alert(settings, own, trigger, at, *args, **kwargs)
        finally:
            if trigger != "Visitor":  # never silenced, so what it held back is for the alert beside it to look at
                later = missed.pop(e["key"], None)
        # one that came after a false alarm's pictures were taken could be someone real: it gets its own look (#78)
        if silenced and later and (later[1] - at).total_seconds() > e["watch"].get(KIND_OF[trigger], 0):
            await _run(settings, e, *later)

    def _drop(e: dict, trigger: str, clock: tuple[str, str], at, camera: str | None, ears: tuple) -> bool:
        """Whether a detection gets no look of its own: the same visit, or its view is being looked at. A ring always does."""
        same = _same_visit(e, trigger, clock, at)
        if busy.get(e["key"]) and trigger != "Visitor":  # not heard yet: that look may find nothing (#78)
            missed[e["key"]] = (trigger, at, camera)
            return True
        if same:  # a burst goes on as long as the detections do
            for w in ears:
                pace.heard(w, time.time())
        return same

    async def _run(settings: dict, e: dict, trigger: str, at, camera: str | None) -> None:
        """Alert if anyone pushes this; otherwise unpushed.py, asking the same question, describes it for the card."""
        if "box" in e:
            return await _run_box(settings, e, trigger, at, camera)
        if e.get("every_motion"):
            return await _run_every(settings, e, trigger, at, camera)
        try:
            who = await prefs.async_pushers(hass, e, prefs.CARD_KIND[trigger], at)
            who_by, wanted, hush = await prefs.async_event_wants(hass, e, KIND_OF[trigger], at)
        except Exception as err:  # noqa: BLE001
            log.warning("Alert %s: couldn't tell whose phones want it: %s", e["key"], err)
            return
        if not who and not wanted:
            return
        if trigger == "Visitor":
            who, who_by = prefs.unpaced(who), {k: prefs.unpaced(prefs.as_loud(w, who)) for k, w in who_by.items()}
        ears = (who, *who_by.values())
        if _drop(e, trigger, (e["key"], trigger), at, camera, ears):
            return
        await _look(settings, e, trigger, at, camera, who, wanted, who_by, hush=hush, ears=ears)

    async def _run_every(settings: dict, e: dict, trigger: str, at, camera: str | None) -> None:
        """Every motion, and the camera's own tags, described (#63), whoever picks what: the AI decides what it was."""
        try:
            who_saw = {VIEW_CARD.get(k, k): await prefs.async_pushers(hass, e, VIEW_CARD.get(k, k), at) for k in e["kinds"]}
            who_by, wanted, hush = {}, [], {}
            for k in {"person", "vehicle", "animal"} & set(e["kinds"]):
                b, w, h = await prefs.async_event_wants(hass, e, k, at)
                who_by, wanted, hush = who_by | b, wanted + w, hush | h
        except Exception as err:  # noqa: BLE001
            log.warning("Alert %s: couldn't tell whose phones want it: %s", e["key"], err)
            return
        if trigger == "Visitor":  # only for those who pick the doorbell: to others it's whoever the AI saw
            rings = who_saw["doorbell"]
            who_saw, who_by = ({k: prefs.unpaced(prefs.as_loud(w, rings), rings) for k, w in by.items()} for by in (who_saw, who_by))
        ears = (*who_saw.values(), *who_by.values())
        # one clock: the camera's motion and its tags come together, and the AI says what it was
        if _drop(e, trigger, (e["key"], "*"), at, camera, ears):
            return
        await _look(settings, e, trigger, at, camera, {}, wanted, who_by, who_saw, hush, ears)

    async def _late_verdict(ch: int, at, data: dict) -> None:
        """Judge a motion once FLIP seconds have passed: one the camera turned day or night around isn't counted (#63)."""
        await asyncio.sleep(max(0.0, FLIP - (dt_util.utcnow() - at).total_seconds()))
        st = hass.states.get(day_night.get(ch) or "")
        flip = bool(st and abs((st.last_changed - at).total_seconds()) <= FLIP)
        await _service(DOMAIN, "tuning_verdict", data | ({"flip": True} if flip else {}), response=True)

    async def _start() -> None:
        settings = await hass.async_add_executor_job(_read)
        visits.lull = settings.get("cooldown", HOUSE["cooldown"])
        host = hosts["host"] = config_entry.runtime_data.host
        found, errors = views(settings, camera_names(host.api), detects(host.api))
        for err in errors:
            log.error("%s: %s", SETTINGS_FILE, err)
        if not found:
            return
        # every camera's small stream: boxes now, and pictures without waiting on a camera later
        feeds = await alert_frames.start_feeds(hass, host)
        config_entry.async_on_unload(lambda: alert_frames.stop_feeds(feeds))
        reg = er.async_get(hass)

        def _entity(domain: str, ch: int, key: str) -> str | None:
            return next(filter(None, (reg.async_get_entity_id(domain, DOMAIN, u) for u in unique_ids(host, ch, key))), None)

        for e in found:
            if e["channel"] not in host.api.channels:
                log.error("%s: %s: the NVR has no channel %s", SETTINGS_FILE, e["key"], e["channel"])
                continue
            camera = _entity("camera", e["channel"], "sub") or _entity("camera", e["channel"], "main")
            if dn := _entity("sensor", e["channel"], "day_night_state"):
                day_night[e["channel"]] = dn
            sensors = {}
            for kind in e["kinds"]:
                if sensor := _entity("binary_sensor", e["channel"], KINDS[kind][0]):
                    sensors[sensor] = KINDS[kind][1]
            if not sensors:
                continue

            # @callback: without it HA runs this in a worker thread, and the alert task is dropped unstarted
            @callback
            def _on(event, e=e, sensors=sensors, camera=camera) -> None:
                old, new = event.data["old_state"], event.data["new_state"]
                if new is None or new.state != "on" or old is None or old.state == "on":
                    return
                config_entry.async_create_background_task(
                    hass, _run(settings, e, sensors[new.entity_id], new.last_changed, camera), f"reolink alert {e['key']}")

            config_entry.async_on_unload(async_track_state_change_event(hass, list(sensors), _on))
            log.info("Alerts on: %s watches %s", e["key"], ", ".join(sorted(sensors)))

    config_entry.async_create_background_task(hass, _start(), "reolink alerts setup")


def picture_name(view: str, t: float) -> str:
    return f"{view}-{int(t)}.jpg"


def keep_picture(src: str, folder: Path, name: str, now: float | None = None) -> None:
    """Copy an alert's snapshot under its own name, and drop ones past KEEP_PICTURES seconds old.

    Its own name, not ?query: the app encodes the ? into the path and gets a 404 (seen 2026-12-02)."""
    import shutil
    import time

    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, folder / name)
    cutoff = (now or time.time()) - KEEP_PICTURES
    for f in folder.glob("*.jpg"):
        if f.stat().st_mtime < cutoff:
            f.unlink(missing_ok=True)


def _write(path: str, content: bytes) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(content)


if __name__ == "__main__":  # python3 pushes.py
    from datetime import datetime

    names = {"doorbell": 5, "side yard": 3}
    found, errors = views({"views": {
        "front_door": {"camera": "Doorbell", "name": "Front door", "watch": {"visitor": 0, "animal": 3}, "priority": 1},
        "street": {"camera": "doorbell", "watch": ["Person", "vehicle"], "captions": {"person": 130}},
        "side_yard": {"camera": "Side Yard", "push": ["person"], "look": "plain"},
        "attic": {"camera": "Attic"},
        "no_camera": {"name": "nothing to look through"},
    }}, names)
    assert [e["key"] for e in found] == ["front_door", "street", "side_yard"]
    assert found[0] == {"key": "front_door", "channel": 5, "kinds": ["animal", "visitor"], "watch": {"animal": 3, "visitor": 0},
                        "captions": {}, "look": "describe", "title": "Front door"}
    assert found[1]["watch"] == {"person": 5, "vehicle": 10} and found[1]["captions"] == {"person": 130}, "default seconds"
    assert found[2]["kinds"] == list(KINDS) and found[2]["look"] == "plain", "a view without watch takes the rest"
    assert found[2]["title"] == "Side yard"
    assert errors == ["front_door: priority does nothing now: each person picks how loud their alerts are in the card's Settings",
                      "side_yard: push does nothing now: each person picks what reaches their phone in the card's Settings",
                      "attic: no camera called Attic (the NVR has doorbell, side yard)"], errors
    assert route(found, 5, "vehicle")["key"] == "street" and route(found, 5, "visitor")["key"] == "front_door"
    assert route(found, 5, "motion") is None, "nobody watches it: no alert"
    assert route(found, 9, "person") is None
    assert views({}) == ([], [])
    assert views({"views": {"x": {"camera": 2}}})[0][0]["channel"] == 2, "a camera by its channel"
    two, errs = views({"views": {"a": {"camera": 1, "watch": {"person": 5, "dog": 1, "vehicle": 999}},
                                 "b": {"camera": 1, "watch": ["person"], "captions": ["person", "animal"]},
                                 "c": {"camera": 1}, "d": {"camera": 1, "look": "loud"}, "e": {"camera": 1, "watch": "all"}}})
    assert [e["kinds"] for e in two] == [["person", "vehicle"], [], ["animal", "visitor", "motion"], [], []], two
    assert two[0]["watch"]["vehicle"] == 10 and two[3]["look"] == "describe"
    assert len(errs) == 7 and "can't have dog" in errs[0] and "vehicle needs whole seconds" in errs[1] \
        and "already a's" in errs[2] and "look is describe or plain" in errs[3] and "a list of kinds" in errs[4] \
        and "d: say what it watches: c already takes" in errs[5] and "b: captions person, animal" in errs[6], errs

    # COMPAT: remove after 2027-01-03 (views written under cameras: before #38)
    old, errs = views({"cameras": {
        "doorbell": {"channel": 5, "title": "Front door", "clip": False},
        "street": {"channel": 5, "kinds": ["person", "vehicle"], "clip": False, "clip_seconds": 130, "describe": ["person"]},
        "garage": {"channel": 0, "clip_seconds": 60, "describe": "event"},
    }})
    assert [(e["key"], e["watch"]) for e in old] == [
        ("doorbell", {"animal": 0, "visitor": 0, "motion": 0}), ("street", {"person": 0, "vehicle": 0}),
        ("garage", {"person": 15, "vehicle": 60, "animal": 15, "visitor": 15, "motion": 15})], old
    assert old[1]["captions"] == {"person": 130} and set(old[2]["captions"]) == {"person", "vehicle", "animal", "visitor"}
    assert len(errs) == 1 and "before camera-card#38" in errs[0], errs

    assert frame_times(0) == [0.0] and frame_times(7) == [0, 1, 2, 3, 4, 5, 6, 7]
    assert len(frame_times(10)) == MAX_FRAMES and frame_times(10)[-1] == 10

    assert said({"text": " A man is leaving through the gate. \n"}, "Side yard") == "A man is leaving through the gate."
    assert said(None, "Side yard") == said({"text": " "}, "Side yard") == "Side yard camera alert."
    assert verdict_data(3, "Person", {"seen": {"person": "no", "vehicle": None}}) == \
        {"channel": 3, "trigger": "Person", "person": "no", "vehicle": "", "animal": ""}
    assert verdict_data(3, "Person", None)["person"] == ""

    side = found[2]
    a = app_notification(side, "Someone was spotted.", "/api/reolink/alert-picture/side_yard-1.jpg", "/cams/0?live=camera.side_yard_fluent", "urgent")
    assert a == {"title": "Side yard", "message": "Someone was spotted.",
                 "data": {"image": "/api/reolink/alert-picture/side_yard-1.jpg", "url": "/cams/0?live=camera.side_yard_fluent",
                          "clickAction": "/cams/0?live=camera.side_yard_fluent", "push": {"interruption-level": "time-sensitive"}}}
    from prefs import LEVELS
    assert tuple(IOS) == LEVELS and [app_notification(side, "x", None, None, k)["data"]["push"]["interruption-level"] for k in LEVELS] \
        == ["passive", "active", "time-sensitive", "critical"]
    assert views({"views": {"a": {"camera": 1, "cooldown": 0}}})[1] == ["a: cooldown is one setting for the whole house now, at the top of the file"]

    v = Visits(60)
    assert not v.same(("yard", "Person"), 100), "nothing open yet"
    v.begin(("yard", "Person"), 100)
    assert v.same(("yard", "Person"), 103) and v.same(("yard", "Person"), 160), "each detection keeps the visit going"
    assert not v.same(("yard", "Vehicle"), 161), "each kind its own clock"
    assert not v.same(("yard", "Person"), 220), "a quiet minute: a new visit"
    v.begin(("yard", "Animal"), 400)
    v.begin(("yard", "Vehicle"), 390)
    v.begin(("gate", "Animal"), 400)
    v.forget("yard", 400)
    assert not v.same(("yard", "Animal"), 405), "nothing was there: the next one is a new visit (#78)"
    assert v.same(("yard", "Vehicle"), 405) and v.same(("gate", "Animal"), 405), "an earlier visit, or another view's, stays open"
    v.lull = 0
    v.begin(("yard", "Person"), 300)
    assert not v.same(("yard", "Person"), 300), "0: every detection alerts"

    import os
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        src, pics = Path(d, "latest.jpg"), Path(d, PICTURES)
        src.write_bytes(b"one")
        keep_picture(str(src), pics, "yard-1.jpg")
        os.utime(pics / "yard-1.jpg", (1, 1))  # long ago
        src.write_bytes(b"two")
        keep_picture(str(src), pics, "yard-2.jpg")
        assert sorted(p.name for p in pics.iterdir()) == ["yard-2.jpg"] and (pics / "yard-2.jpg").read_bytes() == b"two"

    import yaml

    example = yaml.safe_load((Path(__file__).parents[2] / "alerts/example.yaml").read_text())
    found, errors = views(example, {"doorbell": 5, "garage": 0, "side yard": 3, "crawl space": 2})
    assert not errors and [e["key"] for e in found] == ["front_step", "garage", "side_yard", "street", "parking", "crawl_space"], (found, errors)
    assert route(found, 5, "vehicle")["key"] == "street" and route(found, 5, "visitor")["key"] == "front_step"

    # Boxes (#39): they share their camera's kinds, but a detection is routed to the camera's own view
    found, errors = views({"views": {
        "street": {"camera": 5, "watch": ["person", "vehicle"]},
        "spot": {"camera": 5, "box": [0.1, 0.5, 0.3, 0.7], "ask": " Is a car parking here? ", "watch": {"vehicle": 8}},
        "no_ask": {"camera": 5, "box": [0, 0, 1, 1], "watch": ["vehicle"]},
        "no_watch": {"camera": 5, "box": [0, 0, 1, 1], "ask": "?"},
        "backwards": {"camera": 5, "box": [0.5, 0, 0.2, 1], "ask": "?", "watch": ["vehicle"]},
    }})
    assert [e["key"] for e in found] == ["street", "spot"], found
    assert found[1]["box"] == [0.1, 0.5, 0.3, 0.7] and found[1]["kinds"] == ["vehicle"]
    assert found[1]["events"] == [{"key": "yes", "id": "spot.yes", "name": "Spot", "ask": "Is a car parking here?"}], \
        "COMPAT: a lone ask is one event, named for the view"
    assert "box" not in found[0] and route(found, 5, "vehicle")["key"] == "street"
    assert route([found[1]], 5, "vehicle") is None, "a box alone holds no recordings"
    assert [e.split(":")[0] for e in errors] == ["no_ask", "no_watch", "backwards"], errors

    # A whole camera's own kinds (#44): each from one of its detections, always asked
    found, errors = views({"views": {"garage": {"camera": 0, "watch": ["animal", "person"], "events": {
        "rat": {"name": "Rat", "from": "Animal", "ask": "A rat?", "emoji": "🐀"}, "kid": {"name": "Kid", "from": "vehicle", "ask": "?"},
        "free": {"name": "Free", "from": "person"}}}}})
    assert found[0]["events"] == [{"key": "rat", "id": "garage.rat", "name": "Rat", "ask": "A rat?", "emoji": "🐀", "from": "animal"}]
    assert errors == ["garage: event kid needs from (one of person, animal) and an ask",
                      "garage: event free needs from (one of person, animal) and an ask"], errors
    assert views({"views": {"spot": {"camera": 0, "box": [0, 0, 1, 1], "watch": ["person"],
                                     "events": {"a": {"name": "A", "from": "person"}}}}})[1] == \
        ["spot: from is for a view without a box: a box's events come from what it watches"]
    rat = found[0]["events"]
    assert event_labels(rat, {"rat": 0.6}, {}) == [(rat[0], "Rat")] and event_labels(rat, {"rat": None}, {}) == []
    assert [x for _, x in event_labels(rat, {"rat": 0.35}, {"sure": 0.5, "maybe": 0.3})] == ["Maybe a rat"]
    assert event_labels(rat, {"rat": 0.2}, {}) == [] and event_labels([{"key": "o", "name": "Owl"}], {"o": 0.4}, {})[0][1] == "Maybe an owl"
    found, errors = views({"views": {"garage": {"camera": 0, "watch": ["animal"], "events": {
        "bug": {"name": "Bugs", "from": "animal", "ask": "A bug?", "silence": True}}}}})
    bug = found[0]["events"]
    assert bug[0]["silence"] and not errors, (bug, errors)
    assert event_labels(bug, {"bug": 0.4}, {"sure": 0.5, "maybe": 0.3}) == [], "silenced on a sure yes only: a maybe stays an animal"
    assert event_labels(bug, {"bug": 0.6}, {"sure": 0.5}) == [(bug[0], "Bugs")]
    assert views({"views": {"spot": {"camera": 0, "box": [0, 0, 1, 1], "watch": ["person"],
                                     "events": {"a": {"name": "A", "silence": True}}}}})[1] == \
        ["spot: silence is for a view without a box: it takes a detection out of its kind"]

    # A box's own events (#47): what people pick; one without a question is free
    found, errors = views({"views": {"mail": {"camera": 5, "name": "Mail", "box": [0, 0, 1, 1], "watch": ["person"], "events": {
        "near": {"name": "Someone at the mailbox"}, "opened": {"name": "Mailbox opened", "ask": "A hand in it?"},
        "Bad Key": {"name": "x"}, "unnamed": {"ask": "?"}}}}})
    assert [(v["id"], v["name"], v["ask"]) for v in found[0]["events"]] == [
        ("mail.near", "Someone at the mailbox", None), ("mail.opened", "Mailbox opened", "A hand in it?")], found
    _, errs = views({"views": {"mail": {"camera": 5, "box": [0, 0, 1, 1], "ask_box": [0.5, 0, 0.2, 1], "watch": ["person"],
                                        "events": {"opened": {"name": "Opened", "ask": "?"}}}}})
    assert errs == ["mail: ask_box is [left, top, right, bottom], fractions from 0 to 1, not [0.5, 0, 0.2, 1]"], errs
    assert errors == ["mail: event Bad Key: name it with lower-case letters, digits and _",
                      "mail: event unnamed needs a name, as people will pick it"], errors
    asks = {"mail": {"name": "The mail came", "ask": ["A carrier?", "At the box?"], "sure": 0.45}}
    found, errs = views({"views": {"mail": {"camera": 5, "box": [0, 0, 1, 1], "watch": ["person"], "events": asks}}})
    assert not errs and found[0]["events"][0]["ask"] == "A carrier? And: At the box?", errs
    assert views({"views": {"yard": {"camera": 5, "events": {"mail": asks["mail"] | {"from": "person"}}}}})[1] == \
        ["yard: event mail: several questions, and its own sure, are for a view with a box"]
    found, errors = views(example, {"doorbell": 5, "garage": 0, "side yard": 3, "crawl space": 2})
    assert [v["id"] for v in found[4]["events"]] == ["parking.moved", "parking.parks"], found[4]

    # What a camera can't detect: never a leftover, and an error when asked for
    able = {5: set(KINDS), 0: {"person", "vehicle", "animal", "motion"}}
    found, errors = views({"views": {"garage": {"camera": 0}, "porch": {"camera": 0, "watch": ["visitor"]}}}, None, able)
    assert found[0]["kinds"] == ["person", "vehicle", "animal", "motion"] and found[1]["kinds"] == [], found
    assert errors == ["porch: its camera can't detect visitor"], errors
    _, errors = views({"views": {"mail": {"camera": 0, "emoji": "x", "wach": [], "box": [0, 0, 1, 1], "watch": ["person"],
                                          "events": {"near": {"name": "Near", "emojy": "x"}}}}})
    assert errors == ["mail: emoji: it goes on an event, as in {name: ..., emoji: ...}", "mail: wach: did you mean watch?",
                      "mail: event near: emojy: did you mean emoji?"], errors
    print("ok")
