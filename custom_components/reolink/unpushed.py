"""Describe detections that don't push, so the card can say what happened, and judge them for Auto-Tune.

Not part of upstream HA: added by camera-card (#10). Settings entries in /config/camera_alerts.yaml
with a `channel` take part. A detection someone pushes to their phone is left to the alert (pushes.py).
Otherwise the camera's `describe` list decides, and Auto-Tune (#3) may ask too: one
paid call serves both, and its sentence is kept either way.
"""
from datetime import timedelta

# HA is imported inside async_setup_unpushed so the self-check at the bottom runs without it.

SETTINGS_FILE = "camera_alerts.yaml"
DESCRIBER = "/config/camera-alerts/describe.py"
TRIGGERS = {"person": "Person", "vehicle": "Vehicle", "pet": "Animal", "visitor": "Visitor", "motion": "Motion"}
WRITE = 5  # seconds for the NVR to finish writing a recording
IN_FLIGHT = 4  # footage fetches at once, all cameras


# kept in step with alerts/describe.py, which isn't installed next to the integration
KINDS = ("person", "vehicle", "animal", "visitor", "motion")
# COMPAT: remove after 2026-12-28 (the levels `describe` took before it was a list)
OLD_LEVELS = {"push": [], "event": ["person", "vehicle", "animal", "visitor"], "motion": list(KINDS)}


def covers(describe, trigger: str) -> bool:
    """Whether a camera's `describe` list (what to describe that isn't pushed) has this trigger."""
    kinds = OLD_LEVELS.get(describe, describe) if isinstance(describe, str) else describe or []
    if bad := [k for k in kinds if str(k).lower() not in KINDS]:
        raise ValueError(f"describe lists {', '.join(map(str, bad))}: each must be one of {', '.join(KINDS)}")
    return trigger.lower() in [str(k).lower() for k in kinds]


def plan(cameras: dict, ch: int, trigger: str, tuning: bool, alerted: bool) -> tuple[str, bool] | None:
    """(settings entry to ask, whether its `describe` list wants it), or None when there's nothing to do.

    alerted: someone pushes this, so the alert describes and judges it."""
    here = [(name, cfg) for name, cfg in (cameras or {}).items() if (cfg or {}).get("channel") == ch]
    if alerted:
        return None
    for name, cfg in here:
        if covers(cfg.get("describe"), trigger):
            return name, True
    return (here[0][0], False) if tuning and here else None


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
            "python3", settings.get("describer", DESCRIBER), *args,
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
        try:  # the same question pushes.py asks, so exactly one of them describes it
            alerted = bool(await prefs.async_push_targets(hass, ch, prefs.CARD_KIND[trigger]))
        except Exception as err:  # noqa: BLE001 - then pushes.py doesn't alert either
            log.warning("Unpushed ch %s %s: couldn't tell who pushes it: %s", ch, trigger, err)
            alerted = False
        tune = await _verdict(ch, trigger)
        todo = plan(settings.get("cameras"), ch, trigger, bool(tune.get("tuning_mode")), alerted)
        if not todo:
            return
        name, wanted = todo
        clip = int(settings["cameras"][name].get("clip_seconds", 15))
        # a second detection inside footage already being taken is the same moment
        if at.timestamp() - last.get((name, trigger), 0) < clip:
            return
        last[(name, trigger)] = at.timestamp()
        # waiting holds no slot: detections the NVR never records (doorbell cars) mustn't crowd out people
        await asyncio.sleep(clip + WRITE)
        async with slots:
            try:
                # no lead-in: the NVR refuses a range that starts before the recording does
                frames = await _call("save_keyframes", {
                    "channel": ch, "start": at, "end": at + timedelta(seconds=clip), "width": 1920,
                    "focus": entity_id, "pictures": 16})
            except Exception as err:  # noqa: BLE001 - no recording (the NVR records only some detections)
                log.debug("Unpushed %s %s: no footage: %s", name, trigger, err)
                return
        files = (frames or {}).get("files") or []
        if not files:
            return
        if not wanted and not (await _verdict(ch, trigger, judge=True)).get("judge"):
            return
        status, out = await _describe(settings, name, trigger, files, anyway=not wanted)
        seen = out.get("seen") or {}
        if tune.get("tuning_mode") and any(seen.values()):
            await _verdict(ch, trigger, **{k: v or "" for k, v in seen.items()})
        text = (out.get("text") or "").strip()
        if status == 0 and text:
            await _call("keep_description", {"channel": ch, "time": at, "text": text}, response=False)
        elif status == 3 and text:
            await prefs.async_warn(hass, settings, "Camera descriptions", text)
        elif status not in (0, 3):
            log.warning("Unpushed %s %s: describer exited %s", name, trigger, status)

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
    cams = {
        "door": {"channel": 5},
        "street": {"channel": 5, "describe": ["person"]},
        "yard": {"channel": 1, "describe": ["Vehicle", "motion"]},
        "old": {"channel": 7, "describe": "event"},
        "shed": {"channel": 3},
        "loose": {"describe": "motion"},
    }
    assert plan(cams, 5, "Visitor", True, True) is None, "pushed: the alert describes and judges it"
    assert plan(cams, 5, "Person", False, False) == ("street", True), "a second entry on one channel"
    assert plan(cams, 5, "Person", True, True) is None, "pushed wins over the describe list"
    assert plan(cams, 5, "Vehicle", False, False) is None, "only what the list names"
    assert plan(cams, 5, "Motion", True, False) == ("door", False), "auto-tune alone still gets its call"
    assert plan(cams, 1, "Motion", False, False) == ("yard", True)
    assert plan(cams, 3, "Animal", False, False) is None
    assert plan(cams, 3, "Animal", True, False) == ("shed", False)
    assert plan(cams, 7, "Person", False, False) == ("old", True) and plan(cams, 7, "Motion", False, False) is None, "old levels"
    assert plan(cams, 8, "Person", True, False) is None, "no entry has this channel"
    try:
        covers(["people"], "Person")
        raise AssertionError("a misspelt kind must not quietly describe nothing")
    except ValueError:
        pass
    assert plan(None, 5, "Person", True, False) is None
    print("ok")
