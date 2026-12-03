"""Described camera alerts: when a camera detects what someone pushes to their phone, send what it saw.

Not part of upstream HA: added by camera-card (#2). Who gets what is each person's pick in the card's
Settings (prefs.py, #34); how an alert is worded comes from its view, an entry in /config/camera_alerts.yaml
(see alerts/example.yaml, #35), read at startup. Each alert: wait for its footage (or take a snapshot), have the
describer word it, let Auto-Tune decide whether to push, push to those phones, keep the words for the card,
then cool down.
"""
from datetime import timedelta
from pathlib import Path

# HA is imported inside async_setup_pushes so the self-check at the bottom runs without it.

KINDS = {  # push kind -> (the binary sensor's key in this integration, the trigger the describer is told)
    "person": ("person", "Person"),
    "vehicle": ("vehicle", "Vehicle"),
    "animal": ("pet", "Animal"),  # the "pet" and "animal" sensors share this key
    "visitor": ("visitor", "Visitor"),
    "motion": ("motion", "Motion"),
}
DEFAULTS = {"clip": True, "clip_seconds": 15, "priority": 0, "cooldown": 600}
LEAD = 5  # seconds of footage before the trigger: by then the person is often already in view
WRITE = 5  # seconds the NVR takes to finish writing footage
WIDTH = 1920  # 1280 missed a distant adult; same Gemini cost
DESCRIBE_TIMEOUT = 60
PICTURES = "alert-pictures"  # under www/, so served at /local/alert-pictures/
KEEP_PICTURES = 2 * 86400


def views(settings: dict) -> tuple[list[dict], list[str]]:
    """Each view (an entry with a channel), defaults filled in, with the kinds of detection it covers.

    Each kind on a camera is one view's: the kinds a view lists, and the camera's first view takes the rest."""
    out, errors, owner = [], [], {}  # (channel, kind) -> the view that covers it
    for key, cfg in ((settings or {}).get("cameras") or {}).items():
        cfg = cfg or {}
        if "push" in cfg:  # COMPAT: remove after 2027-01-02 (push lists, before each person picked in Settings)
            errors.append(f"{key}: push does nothing now: each person picks what reaches their phone in the card's Settings")
        if not isinstance(cfg.get("channel"), int):
            continue
        ch, listed = cfg["channel"], [str(k).lower() for k in cfg.get("kinds") or []]
        if bad := [k for k in listed if k not in KINDS]:
            errors.append(f"{key}: kinds lists {', '.join(bad)}: each must be one of {', '.join(KINDS)}")
        e = {**DEFAULTS, **{k: cfg[k] for k in DEFAULTS if k in cfg}}
        e |= {"key": key, "channel": ch, "kinds": [], "title": cfg.get("title") or key.replace("_", " ").capitalize()}
        for k in (k for k in KINDS if k in listed):
            if (ch, k) in owner:
                errors.append(f"{key}: {k} on channel {ch} is already {owner[ch, k]}'s")
            else:
                owner[ch, k] = key
                e["kinds"].append(k)
        out.append(e)
    for ch in dict.fromkeys(e["channel"] for e in out):
        first = next(e for e in out if e["channel"] == ch)
        first["kinds"] = [k for k in KINDS if k in first["kinds"] or (ch, k) not in owner]
    for e in out:
        if not e["kinds"]:
            errors.append(f"{e['key']}: covers nothing: list its kinds, or the camera's other views cover them all")
        cfg = settings["cameras"][e["key"]] or {}
        d = cfg.get("describe")
        if isinstance(d, list) and (off := [k for k in d if str(k).lower() in KINDS and str(k).lower() not in e["kinds"]]):
            errors.append(f"{e['key']}: describe lists {', '.join(map(str, off))}, which another view on its camera covers")
    return out, errors


def route(found: list[dict], ch: int, kind: str) -> dict | None:
    """The view a detection belongs to."""
    return next((e for e in found if e["channel"] == ch and kind in e["kinds"]), None)


def footage_seconds(e: dict, trigger: str) -> int:
    """Only a vehicle needs long footage (a drive-in takes most of a minute); a person alert shouldn't wait for it."""
    return e["clip_seconds"] if trigger == "Vehicle" else min(e["clip_seconds"], DEFAULTS["clip_seconds"])


def ranges(t, clip_seconds: int) -> list[tuple]:
    """Keyframe ranges to try in turn: with a lead-in, then without (the NVR refuses a start before the recording's)."""
    return [(t - timedelta(seconds=LEAD), t + timedelta(seconds=clip_seconds)),
            (t, t + timedelta(seconds=clip_seconds))]


def said(out: dict | None, title: str) -> str:
    """The alert's words from the describer's JSON; the last resort is for the describer itself failing."""
    text = ((out or {}).get("text") or "").strip()
    return text or f"{title} camera alert."


def verdict_data(channel: int, trigger: str, out: dict | None) -> dict:
    seen = (out or {}).get("seen") or {}
    return {"channel": channel, "trigger": trigger} | {k: seen.get(k) or "" for k in ("person", "vehicle", "animal")}


def app_notification(e: dict, text: str, tune: dict | None, image: str | None, page: str | None) -> dict:
    """The same alert for the Home Assistant app (#33): picture, a tap opens the live view, priority as iOS levels."""
    data: dict = {}
    if image:
        data["image"] = image
    if page:
        data |= {"url": page, "clickAction": page}  # iOS reads url, Android clickAction
    # As Pushover shows them: time-sensitive (through Focus), and Pushover's quiet priorities as passive
    data["push"] = {"interruption-level": "time-sensitive" if e["priority"] >= 0 else "passive"}
    return {"title": e["title"], "message": ("[TUNING] " if tune and tune.get("tuning") else "") + text, "data": data}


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

    import yaml

    from homeassistant.components.camera import async_get_image
    from homeassistant.core import callback
    from homeassistant.helpers import entity_registry as er
    from homeassistant.helpers.event import async_track_state_change_event

    from .const import DOMAIN
    from . import prefs  # module, not function: the test swaps in its own targets
    from .tuning import SETTINGS_FILE

    log = logging.getLogger(__name__)
    path = hass.config.path(SETTINGS_FILE)
    busy: set[str] = set()  # one alert per view at a time, through its cooldown; triggers meanwhile are dropped

    def _read() -> dict:
        try:
            with open(path) as f:
                return yaml.safe_load(f) or {}
        except FileNotFoundError:
            return {}

    async def _describe(describer: str, e: dict, trigger: str, files: list[str]) -> dict | None:
        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable, describer, "--json", path, e["key"], trigger, *files,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        except OSError as err:
            log.warning("Alert %s: can't run the describer %s: %s", e["key"], describer, err)
            return None
        try:
            async with asyncio.timeout(DESCRIBE_TIMEOUT):
                stdout, stderr = await proc.communicate()
        except TimeoutError:
            proc.kill()
            await proc.wait()
            log.warning("Alert %s: the describer took over %ss", e["key"], DESCRIBE_TIMEOUT)
            return None
        if stderr.strip():
            log.info("Alert %s answers:\n%s", e["key"], stderr.decode(errors="replace").rstrip())
        if proc.returncode != 0:
            log.warning("Alert %s: the describer exited %s", e["key"], proc.returncode)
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

    async def _alert(settings: dict, e: dict, trigger: str, at, camera: str | None, targets: list[str]) -> None:
        plain = trigger == "Motion"  # never described, for now: the owner's call (2026-12-02), as motion is mostly noise
        snapshot = None
        if camera:
            try:
                image = await async_get_image(hass, camera)
                snapshot = hass.config.path("www", f"{e['key']}_latest.jpg")
                await hass.async_add_executor_job(_write, snapshot, image.content)
            except Exception as err:  # noqa: BLE001 - a push without a picture beats none
                log.warning("Alert %s: no snapshot from %s: %s", e["key"], camera, err)
                snapshot = None
        files = [snapshot] if snapshot and not plain else []
        if e["clip"] and not plain:
            seconds = footage_seconds(e, trigger)
            await asyncio.sleep(seconds + WRITE)
            files = []
            for start, end in ranges(at, seconds):
                frames = await _service(DOMAIN, "save_keyframes", {
                    "channel": e["channel"], "start": start.isoformat(), "end": end.isoformat(), "width": WIDTH},
                    response=True)
                if frames is not None:
                    files = frames.get("files") or []
                    break
        describer = settings.get("describer") or hass.config.path("camera-alerts", "describe.py")
        # With no files (motion, or the NVR busy) this still runs, and words it plainly without asking the model.
        out = await _describe(describer, e, trigger, files)
        text = said(out, e["title"])
        # Unseen motion has nothing to judge, and one still can't show a car moving (the street's questions
        # ask that): a verdict on either would count a real one as a false alarm (seen 2026-12-03).
        tune = None if plain or (trigger == "Vehicle" and len(files) < 2) else await _service(DOMAIN, "tuning_verdict", verdict_data(e["channel"], trigger, out), response=True)
        push = tune.get("push", True) if tune else True
        if push:
            log.info("Alert %s (%s): %s", e["key"], trigger, text)
            dash = settings.get("dashboard")
            page = f"/{dash.strip('/')}?live={camera}" if dash and camera else None
            image = None
            if snapshot:
                name = f"{e['key']}-{int(at.timestamp())}.jpg"
                try:
                    await hass.async_add_executor_job(keep_picture, snapshot, Path(hass.config.path("www", PICTURES)), name)
                    image = f"/local/{PICTURES}/{name}"
                except OSError as err:
                    log.warning("Alert %s: no picture for the app: %s", e["key"], err)
            for svc in targets:
                sent = await _service("notify", svc, app_notification(e, text, tune, image, page))
                log.info("Alert %s (%s) %s notify.%s", e["key"], trigger, "sent through" if sent else "NOT sent through", svc)
        else:
            log.info("Alert %s (%s): not pushed, Auto-Tune calls it a false alarm: %s", e["key"], trigger, text)
        # After the push, so it never delays it: the card shows the same words on this recording.
        await _service(DOMAIN, "keep_description", {"channel": e["channel"], "time": at.isoformat(), "text": text})
        if push:  # a silent false alarm doesn't hold back the next alert
            await asyncio.sleep(e["cooldown"])

    async def _run(settings: dict, e: dict, trigger: str, at, camera: str | None) -> None:
        """Alert if anyone pushes this; otherwise unpushed.py, asking the same question, describes it for the card."""
        try:
            targets = await prefs.async_push_targets(hass, e, prefs.CARD_KIND[trigger])
        except Exception as err:  # noqa: BLE001
            log.warning("Alert %s: couldn't tell whose phones want it: %s", e["key"], err)
            return
        if not targets or e["key"] in busy:
            return
        busy.add(e["key"])
        try:
            await _alert(settings, e, trigger, at, camera, targets)
        finally:
            busy.discard(e["key"])

    async def _start() -> None:
        settings = await hass.async_add_executor_job(_read)
        found, errors = views(settings)
        for err in errors:
            log.error("%s: %s", SETTINGS_FILE, err)
        if not found:
            return
        host = config_entry.runtime_data.host
        reg = er.async_get(hass)

        def _entity(domain: str, ch: int, key: str) -> str | None:
            return next(filter(None, (reg.async_get_entity_id(domain, DOMAIN, u) for u in unique_ids(host, ch, key))), None)

        for e in found:
            if e["channel"] not in host.api.channels:
                log.error("%s: %s: the NVR has no channel %s", SETTINGS_FILE, e["key"], e["channel"])
                continue
            camera = _entity("camera", e["channel"], "sub") or _entity("camera", e["channel"], "main")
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
                if new is None or new.state != "on" or old is None or old.state == "on" or e["key"] in busy:
                    return
                config_entry.async_create_background_task(
                    hass, _run(settings, e, sensors[new.entity_id], new.last_changed, camera), f"reolink alert {e['key']}")

            config_entry.async_on_unload(async_track_state_change_event(hass, list(sensors), _on))
            log.info("Alerts on: %s watches %s", e["key"], ", ".join(sorted(sensors)))

    config_entry.async_create_background_task(hass, _start(), "reolink alerts setup")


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

    found, errors = views({"cameras": {
        "doorbell": {"channel": 5, "title": "Front door", "clip": False, "priority": 1, "cooldown": 0},
        "street": {"channel": 5, "kinds": ["Person", "vehicle"], "describe": ["person"]},
        "side_yard": {"channel": 3, "push": ["person"], "kinds": ["person"]},
        "attic": {"title": "No channel"},
    }})
    assert [e["key"] for e in found] == ["doorbell", "street", "side_yard"]
    assert found[0] == {"key": "doorbell", "channel": 5, "kinds": ["animal", "visitor", "motion"], "title": "Front door",
                        "clip": False, "clip_seconds": 15, "priority": 1, "cooldown": 0}, "the first view takes the rest"
    assert found[1]["kinds"] == ["person", "vehicle"] and found[2]["kinds"] == list(KINDS), "a camera's only view covers all"
    assert found[2]["title"] == "Side yard" and found[2]["cooldown"] == 600 and found[2]["clip"]
    assert len(errors) == 1 and "side_yard: push does nothing" in errors[0], errors
    assert route(found, 5, "vehicle")["key"] == "street" and route(found, 5, "visitor")["key"] == "doorbell"
    assert route(found, 9, "person") is None
    assert views({}) == ([], [])
    two, errs = views({"cameras": {"a": {"channel": 1, "kinds": ["person", "dog"]},
                                   "b": {"channel": 1, "kinds": ["person"], "describe": ["person", "vehicle"]}}})
    assert [e["kinds"] for e in two] == [list(KINDS), []], "two views can't share a kind: the first listed keeps it"
    assert len(errs) == 4 and "dog" in errs[0] and "already a's" in errs[1] and "b: covers nothing" in errs[2] \
        and "b: describe lists person, vehicle" in errs[3], errs

    garage = {"clip_seconds": 60}
    assert footage_seconds(garage, "Vehicle") == 60 and footage_seconds(garage, "Person") == 15
    assert footage_seconds({"clip_seconds": 1}, "Person") == 1

    t = datetime(2026, 11, 28, 9, 0, 0)
    assert ranges(t, 60) == [(datetime(2026, 11, 28, 8, 59, 55), datetime(2026, 11, 28, 9, 1)),
                             (t, datetime(2026, 11, 28, 9, 1))]

    assert said({"text": " A man is leaving through the gate. \n"}, "Side yard") == "A man is leaving through the gate."
    assert said(None, "Side yard") == said({"text": " "}, "Side yard") == "Side yard camera alert."
    assert verdict_data(3, "Person", {"seen": {"person": "no", "vehicle": None}}) == \
        {"channel": 3, "trigger": "Person", "person": "no", "vehicle": "", "animal": ""}
    assert verdict_data(3, "Person", None)["person"] == ""

    side = found[2]
    a = app_notification(side, "Someone was spotted.", None, "/local/alert-pictures/side_yard-1.jpg", "/cams/0?live=camera.side_yard_fluent")
    assert a == {"title": "Side yard", "message": "Someone was spotted.",
                 "data": {"image": "/local/alert-pictures/side_yard-1.jpg", "url": "/cams/0?live=camera.side_yard_fluent",
                          "clickAction": "/cams/0?live=camera.side_yard_fluent", "push": {"interruption-level": "time-sensitive"}}}
    assert app_notification(side | {"priority": -1}, "x", None, None, None)["data"] == {"push": {"interruption-level": "passive"}}
    assert app_notification(found[0], "Someone rang.", None, None, None)["data"] == {"push": {"interruption-level": "time-sensitive"}}

    import os
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        src, pics = Path(d, "latest.jpg"), Path(d, "www", PICTURES)
        src.write_bytes(b"one")
        keep_picture(str(src), pics, "yard-1.jpg")
        os.utime(pics / "yard-1.jpg", (1, 1))  # long ago
        src.write_bytes(b"two")
        keep_picture(str(src), pics, "yard-2.jpg")
        assert sorted(p.name for p in pics.iterdir()) == ["yard-2.jpg"] and (pics / "yard-2.jpg").read_bytes() == b"two"

    import yaml

    example = yaml.safe_load((Path(__file__).parents[2] / "alerts/example.yaml").read_text())
    found, errors = views(example)
    assert not errors and [e["key"] for e in found] == ["doorbell", "garage", "side_yard", "street", "crawl_space"], (found, errors)
    assert route(found, 5, "vehicle")["key"] == "street" and route(found, 5, "visitor")["key"] == "doorbell"
    print("ok")
