"""Describe detections that don't push, so the card can say what happened, and judge them for Auto-Tune.

Not part of upstream HA: added by camera-card (#10). Each detection belongs to one view (pushes.views,
#35). One someone pushes to their phone is left to the alert (pushes.py). Otherwise the view's
`captions` decides, and Auto-Tune (#3) may ask too: one paid call serves both, and its sentence
is kept either way.
"""
from datetime import timedelta

# HA is imported inside async_setup_unpushed so the self-check at the bottom runs without it.

SETTINGS_FILE = "camera_alerts.yaml"
TRIGGERS = {"person": "Person", "vehicle": "Vehicle", "pet": "Animal", "visitor": "Visitor", "motion": "Motion"}
WRITE = 5  # seconds for the NVR to finish writing a recording
IN_FLIGHT = 4  # footage fetches at once, all cameras
TUNE_SECONDS = 15  # of recording, for a detection only Auto-Tune wants judged


def plan(view: dict | None, trigger: str, tuning: bool, alerted: bool) -> tuple[str, bool, int] | None:
    """(view to ask, whether its `captions` wants it, seconds of recording), or None when there's nothing to do.

    view: the one this detection belongs to (pushes.views), if any. alerted: someone pushes it, so the alert
    describes and judges it."""
    if alerted or not view or view.get("every_motion"):  # every_motion: pushes.py describes all of it (#63)
        return None
    kind = trigger.lower()
    if kind in view["captions"]:
        return view["key"], True, view["captions"][kind]
    return (view["key"], False, TUNE_SECONDS) if tuning else None


def async_setup_unpushed(hass) -> None:
    import asyncio
    import json
    import logging

    import yaml

    from homeassistant.const import EVENT_STATE_CHANGED
    from homeassistant.core import callback
    from homeassistant.helpers import entity_registry as er
    from homeassistant.util import dt as dt_util

    from . import prefs
    from .const import DOMAIN
    from .pushes import PRE, camera_names, detects, route, script, views
    from .util import get_host

    log = logging.getLogger(__name__)
    kinds: dict[str, tuple[int, str] | None] = {}  # entity_id -> (channel, trigger), None if not a detection
    last: dict[tuple[str, str], float] = {}  # (entry, trigger) -> when its footage was last taken
    slots = asyncio.Semaphore(IN_FLIGHT)

    def _kind(entity_id: str) -> tuple[int, str] | None:
        if entity_id in kinds:
            return kinds[entity_id]
        reg = er.async_get(hass).async_get(entity_id)
        entries = hass.config_entries.async_loaded_entries(DOMAIN)
        if not reg or reg.platform != DOMAIN or not entries:
            return None  # not cached: the NVR may still be loading
        host = get_host(hass, entries[0].entry_id)  # one NVR, as card_api
        api, found = host.api, None
        for ch in api.channels:
            # as ReolinkChannelCoordinatorEntity names them: by camera UID on an NVR, else by channel
            for prefix in {f"{host.unique_id}_{api.camera_uid(ch)}_", f"{host.unique_id}_{ch}_"}:
                key = reg.unique_id.removeprefix(prefix)
                if key != reg.unique_id and key in TRIGGERS:
                    found = ch, TRIGGERS[key]
        kinds[entity_id] = found
        return found

    def _read() -> dict:
        try:
            with open(hass.config.path(SETTINGS_FILE)) as f:
                return yaml.safe_load(f) or {}
        except FileNotFoundError:
            return {}

    async def _call(service: str, data: dict, response: bool = True):
        return await hass.services.async_call(DOMAIN, service, data, blocking=True, return_response=response)

    async def _verdict(ch: int, trigger: str, **extra) -> dict:
        try:
            return await _call("tuning_verdict", {"channel": ch, "trigger": trigger, **extra})
        except Exception as err:  # noqa: BLE001 - tuning failing must not stop the description
            log.warning("Tuning verdict ch %s %s: %s", ch, trigger, err)
            return {}

    async def _describe(settings: dict, name: str, trigger: str, files: list[str], anyway: bool):
        args = ["--unpushed", *(["--anyway"] if anyway else []), "--json",
                hass.config.path(SETTINGS_FILE), name, trigger, *files]
        proc = await asyncio.create_subprocess_exec(
            "python3", script(settings), *args,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await proc.communicate()
        if err:
            log.debug("describe %s %s: %s", name, trigger, err.decode(errors="replace").strip())
        try:
            return proc.returncode, json.loads(out or b"{}")
        except ValueError:
            return proc.returncode, {}

    async def _handle(entity_id: str, ch: int, trigger: str, at) -> None:
        settings = await hass.async_add_executor_job(_read)
        api = get_host(hass, hass.config_entries.async_loaded_entries(DOMAIN)[0].entry_id).api
        view = route(views(settings, camera_names(api), detects(api))[0], ch, trigger.lower())
        try:  # the same question pushes.py asks, so exactly one of them describes it
            alerted = bool(view and (view.get("every_motion") or await prefs.async_push_targets(hass, view, prefs.CARD_KIND[trigger], at=at)
                                     or (await prefs.async_event_wants(hass, view, trigger.lower(), at))[1]))
        except Exception as err:  # noqa: BLE001 - then pushes.py doesn't alert either
            log.warning("Unpushed ch %s %s: couldn't tell who pushes it: %s", ch, trigger, err)
            alerted = False
        tune = await _verdict(ch, trigger)
        if alerted:
            return  # the alert describes it and keeps its own why
        kind = prefs.CARD_KIND[trigger]
        why = {"view": view["key"] if view else None, "kind": kind,
               "alert": await prefs.async_quiet(hass, view, kind) if view else "no_view"}
        try:
            got = await _quiet(entity_id, ch, trigger, at, settings, view, tune)
        except Exception as err:  # noqa: BLE001 - its why is still kept
            log.warning("Unpushed ch %s %s: %s", ch, trigger, err)
            got = ("", "failed")
        # None: part of a moment already being described. The feed has no moment for motion to explain (#48).
        if got is None or (trigger == "Motion" and not got[0]):
            return
        await _call("keep_description", {"channel": ch, "time": at, "text": got[0], "why": why | {"look": got[1]}}, response=False)

    async def _quiet(entity_id: str, ch: int, trigger: str, at, settings: dict, view, tune: dict) -> tuple[str, str] | None:
        """(text to keep, how describing went) for a detection nobody is alerted about; None: part of one already."""
        todo = plan(view, trigger, bool(tune.get("tuned")), False)
        if not todo:
            return "", "none"
        name, wanted, clip = todo
        # a second detection inside footage already being taken is the same moment
        if at.timestamp() - last.get((name, trigger), 0) < clip:
            return None
        last[(name, trigger)] = at.timestamp()
        # waiting holds no slot: detections the NVR never records (doorbell cars) mustn't crowd out people
        await asyncio.sleep(clip + WRITE)
        async with slots:
            try:
                # from before the detection: someone quick is already gone by then (#67)
                frames = await _call("save_keyframes", {
                    "channel": ch, "start": at - timedelta(seconds=PRE), "end": at + timedelta(seconds=clip), "width": 1920,
                    "focus": entity_id, "pictures": 16})
            except Exception as err:  # noqa: BLE001 - no recording (the NVR records only some detections)
                log.debug("Unpushed %s %s: no footage: %s", name, trigger, err)
                return "", "no_footage"
        files = (frames or {}).get("files") or []
        if not files:
            return "", "no_footage"
        if not wanted and not (await _verdict(ch, trigger, judge=True)).get("judge"):
            return "", "none"
        status, out = await _describe(settings, name, trigger, files, anyway=not wanted)
        seen = out.get("seen") or {}
        if tune.get("tuned") and any(seen.values()):
            await _verdict(ch, trigger, **{k: v or "" for k, v in seen.items()})
        text = (out.get("text") or "").strip()
        how = out.get("how", "described" if status == 0 else "failed")
        how = ("caption" if wanted else "tune") if how == "described" else how
        if status == 3 and text:
            await prefs.async_warn(hass, settings, "Camera descriptions", text)
        elif status not in (0, 3):
            log.warning("Unpushed %s %s: describer exited %s", name, trigger, status)
        return (text if status == 0 else ""), how

    @callback
    def _changed(event) -> None:
        new, old = event.data.get("new_state"), event.data.get("old_state")
        entity_id = event.data["entity_id"]
        if not entity_id.startswith("binary_sensor.") or not new or new.state != "on" or (old and old.state == "on"):
            return
        if kind := _kind(entity_id):
            at = dt_util.as_utc(new.last_changed)
            hass.async_create_background_task(_handle(entity_id, *kind, at), f"reolink unpushed {entity_id}")

    hass.bus.async_listen(EVENT_STATE_CHANGED, _changed)


if __name__ == "__main__":  # python3 unpushed.py
    door = {"key": "door", "captions": {}}
    street = {"key": "street", "captions": {"person": 130}}
    assert plan(door, "Visitor", True, True) is None, "pushed: the alert describes and judges it"
    assert plan(street, "Person", False, False) == ("street", True, 130)
    assert plan(street, "Person", True, True) is None, "pushed wins over captions"
    assert plan(street, "Vehicle", False, False) is None, "only what captions names"
    assert plan(door, "Motion", True, False) == ("door", False, TUNE_SECONDS), "auto-tune alone still gets its call"
    assert plan(None, "Person", True, False) is None, "no view has this detection"
    print("ok")
