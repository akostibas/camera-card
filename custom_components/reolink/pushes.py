"""Described camera alerts: when a camera detects what its settings entry pushes, send what it saw.

Not part of upstream HA: added by camera-card (#2). Driven by the `cameras:` entries in
/config/camera_alerts.yaml that have a `push:` list (see alerts/example.yaml); read at startup.
Each entry: wait for its footage (or take a snapshot), have the describer word it, let Auto-Tune
decide whether to push, push through `notify`, keep the words for the card, then cool down.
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


def entries(settings: dict) -> tuple[list[dict], list[str]]:
    """The camera entries that push, with defaults filled in, and what is wrong with the others."""
    out, errors = [], []
    for key, cfg in ((settings or {}).get("cameras") or {}).items():
        if not (cfg or {}).get("push"):
            continue
        named = [str(k).lower() for k in cfg["push"]]  # as unpushed.py reads it
        kinds = [k for k in named if k in KINDS]
        if bad := [k for k in named if k not in KINDS]:
            errors.append(f"{key}: push can't be {', '.join(map(str, bad))} (choose from {', '.join(KINDS)})")
        if not isinstance(cfg.get("channel"), int):
            errors.append(f"{key}: push needs the camera's NVR channel, e.g. channel: 0")
            continue
        if kinds:
            e = {**DEFAULTS, **{k: cfg[k] for k in DEFAULTS if k in cfg}}
            out.append(e | {"key": key, "channel": cfg["channel"], "kinds": kinds,
                            "title": cfg.get("title") or key.replace("_", " ").capitalize()})
    return out, errors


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


def notification(e: dict, text: str, tune: dict | None, snapshot: str | None, live: str | None) -> dict:
    """notify service data for one alert. tune is reolink.tuning_verdict's answer, None if it failed."""
    data = {"priority": e["priority"]}
    if snapshot:
        data["attachment"] = snapshot
    if live:
        data |= {"url": live, "url_title": "Open live view"}
    return {"title": e["title"], "message": ("[TUNING] " if tune and tune.get("tuning") else "") + text, "data": data}


# The card's name for each trigger, as people pick them in Settings (prefs.KINDS).
CARD_KIND = {"Person": "person", "Vehicle": "vehicle", "Animal": "animal", "Visitor": "doorbell", "Motion": "motion"}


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
    busy: set[str] = set()  # one alert per entry at a time, through its cooldown; triggers meanwhile are dropped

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

    async def _alert(settings: dict, e: dict, trigger: str, at, camera: str | None) -> None:
        snapshot = None
        if camera:
            try:
                image = await async_get_image(hass, camera)
                snapshot = hass.config.path("www", f"{e['key']}_latest.jpg")
                await hass.async_add_executor_job(_write, snapshot, image.content)
            except Exception as err:  # noqa: BLE001 - a push without a picture beats none
                log.warning("Alert %s: no snapshot from %s: %s", e["key"], camera, err)
                snapshot = None
        files = [snapshot] if snapshot else []
        if e["clip"]:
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
        # With no files (NVR busy) this still runs, and words it plainly without asking the model.
        out = await _describe(describer, e, trigger, files)
        text = said(out, e["title"])
        tune = await _service(DOMAIN, "tuning_verdict", verdict_data(e["channel"], trigger, out), response=True)
        push = tune.get("push", True) if tune else True
        if push:
            dash = settings.get("dashboard")
            live = f"homeassistant://navigate/{dash.strip('/')}?live={camera}" if dash and camera else None
            # A shared notify service (e.g. Pushover) is optional: each person's own phones are picked in Settings.
            if not (notify := settings.get("notify")):
                log.info("Alert %s (%s): %s", e["key"], trigger, text)
            elif await _service("notify", notify, notification(e, text, tune, snapshot, live)):
                log.info("Alert %s (%s): %s", e["key"], trigger, text)
            else:
                log.warning("Alert %s (%s) not sent through notify.%s: %s", e["key"], trigger, notify, text)
            page = f"/{dash.strip('/')}?live={camera}" if dash and camera else None
            try:
                targets = await prefs.async_push_targets(hass, e["channel"], CARD_KIND.get(trigger, ""))
            except Exception as err:  # noqa: BLE001 - never hold back the card's words for it
                log.warning("Alert %s: couldn't tell whose phones want it: %s", e["key"], err)
                targets = []
            image = None
            if snapshot and targets:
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
        try:
            await _alert(settings, e, trigger, at, camera)
        finally:
            busy.discard(e["key"])

    async def _start() -> None:
        settings = await hass.async_add_executor_job(_read)
        found, errors = entries(settings)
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
                else:
                    log.error("%s: %s: channel %s has no %s detection", SETTINGS_FILE, e["key"], e["channel"], kind)
            if not sensors:
                continue

            # @callback: without it HA runs this in a worker thread, and the alert task is dropped unstarted
            @callback
            def _on(event, e=e, sensors=sensors, camera=camera) -> None:
                old, new = event.data["old_state"], event.data["new_state"]
                if new is None or new.state != "on" or old is None or old.state == "on" or e["key"] in busy:
                    return
                busy.add(e["key"])
                config_entry.async_create_background_task(
                    hass, _run(settings, e, sensors[new.entity_id], new.last_changed, camera), f"reolink alert {e['key']}")

            config_entry.async_on_unload(async_track_state_change_event(hass, list(sensors), _on))
            log.info("Alerts on: %s pushes %s", e["key"], ", ".join(sorted(sensors)))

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

    found, errors = entries({"cameras": {
        "doorbell": {"channel": 5, "push": ["visitor"], "title": "Front door", "clip": False, "priority": 1, "cooldown": 0},
        "street": {"channel": 5, "describe": "event"},  # shares the channel; never pushes
        "side_yard": {"channel": 3, "push": ["person", "bird"]},
        "attic": {"push": ["person"]},
    }})
    assert [e["key"] for e in found] == ["doorbell", "side_yard"]
    assert found[0] == {"key": "doorbell", "channel": 5, "kinds": ["visitor"], "title": "Front door",
                             "clip": False, "clip_seconds": 15, "priority": 1, "cooldown": 0}
    assert found[1]["title"] == "Side yard" and found[1]["cooldown"] == 600 and found[1]["clip"]
    assert len(errors) == 2 and "bird" in errors[0] and "attic" in errors[1]
    assert entries({}) == ([], [])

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

    side = found[1]
    n = notification(side, "Someone was spotted.", {"tuning": True, "push": True}, "/config/www/side_yard_latest.jpg",
                     "homeassistant://navigate/cams/0?live=camera.side_yard_fluent")
    assert n == {"title": "Side yard", "message": "[TUNING] Someone was spotted.",
                 "data": {"priority": 0, "attachment": "/config/www/side_yard_latest.jpg",
                          "url": "homeassistant://navigate/cams/0?live=camera.side_yard_fluent", "url_title": "Open live view"}}
    assert notification(side, "x", None, None, None) == {"title": "Side yard", "message": "x", "data": {"priority": 0}}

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
    found, errors = entries(example)
    assert not errors and [e["key"] for e in found] == ["doorbell", "garage", "side_yard", "crawl_space"], (found, errors)
    print("ok")
