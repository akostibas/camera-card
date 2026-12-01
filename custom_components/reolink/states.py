"""Camera state: keep yes/no facts about what each camera shows, as sensors (camera-card#6).

Not part of upstream HA: added by camera-card. Settings entries in /config/camera_alerts.yaml with a
`state:` block and a `channel` take part; `state_checks` says when to look (see alerts/example.yaml).
Read at startup. Each look is a still from the camera, asked about by alerts/state.py (one paid call).
A fact's sensor keeps its last answer through failures and restarts.
"""
from datetime import datetime, time, timedelta
from pathlib import Path

# HA is imported inside the functions below so the self-check at the bottom runs without it.

DEFAULTS = {"every": 15, "night": None, "after_vehicle": 60, "gap": 5}
STATE_TIMEOUT = 60
SIGNAL = "reolink_camera_state"


def looks(settings: dict) -> tuple[list[dict], list[str]]:
    """The camera entries that keep state ({key, channel, facts}), and what is wrong with the others."""
    out, errors = [], []
    for key, cfg in ((settings or {}).get("cameras") or {}).items():
        st = (cfg or {}).get("state")
        if not st:
            continue
        if not isinstance(cfg.get("channel"), int):
            errors.append(f"{key}: state needs the camera's NVR channel, e.g. channel: 0")
        elif not st.get("questions") or not st.get("facts"):
            errors.append(f"{key}: state needs both questions and facts")
        else:
            out.append({"key": key, "channel": cfg["channel"], "facts": list(st["facts"]),
                        "after_vehicle": st.get("after_vehicle")})
    names = [f for e in out for f in e["facts"]]
    if dup := sorted({f for f in names if names.count(f) > 1}):
        errors.append(f"facts must be named once across all cameras: {', '.join(dup)}")
    return out, errors


def options(settings: dict) -> dict:
    return DEFAULTS | ((settings or {}).get("state_checks") or {})


def every(opts: dict, now: datetime) -> timedelta:
    """How long between looks at this time of day."""
    night = opts.get("night")
    if night:
        start, end, t = time.fromisoformat(night["from"]), time.fromisoformat(night["to"]), now.time()
        if (start <= t or t < end) if start > end else (start <= t < end):
            return timedelta(minutes=night["every"])
    return timedelta(minutes=opts["every"])


def due(last: datetime | None, opts: dict, now: datetime) -> bool:
    return last is None or now - last >= every(opts, now)


def async_setup_states(hass, config_entry) -> None:
    import asyncio
    import json
    import logging
    import sys
    import tempfile

    import yaml

    from homeassistant.core import callback
    from homeassistant.helpers import entity_registry as er
    from homeassistant.helpers.dispatcher import async_dispatcher_send
    from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_time_interval
    from homeassistant.util import dt as dt_util

    from .const import DOMAIN
    from .pushes import unique_ids
    from .tuning import SETTINGS_FILE

    log = logging.getLogger(__name__)
    path = hass.config.path(SETTINGS_FILE)
    last: dict[str, datetime] = {}  # entry -> when it was last looked at
    busy: set[str] = set()

    def _read() -> dict:
        try:
            with open(path) as f:
                return yaml.safe_load(f) or {}
        except FileNotFoundError:
            return {}

    async def _ask(script: str, key: str, image: bytes) -> tuple[int, dict]:
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as f:
            await hass.async_add_executor_job(f.write, image)
        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable, script, path, key, f.name,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                async with asyncio.timeout(STATE_TIMEOUT):
                    out, err = await proc.communicate()
            except TimeoutError:
                proc.kill()
                await proc.wait()
                return 1, {}
            if err.strip():
                log.info("State %s: %s", key, err.decode(errors="replace").strip())
            try:
                return proc.returncode, json.loads(out or b"{}")
            except ValueError:
                return proc.returncode, {}
        finally:
            Path(f.name).unlink(missing_ok=True)

    async def _look(settings: dict, e: dict, camera, why: str) -> None:
        if e["key"] in busy:
            return
        busy.add(e["key"])
        try:
            last[e["key"]] = dt_util.utcnow()  # a failed look waits its turn too: no retry storm
            try:
                # full size straight from the NVR: the main-stream camera entities ship disabled, and a
                # car at the curb is a few pixels wide in the sub stream
                image = await config_entry.runtime_data.host.api.get_snapshot(e["channel"], "main")
                if not image:
                    raise ValueError("empty picture")
            except Exception as err:  # noqa: BLE001 - the facts keep their last answer
                log.warning("State %s: no picture from channel %s: %s", e["key"], e["channel"], err)
                return
            script = str(Path(settings.get("describer") or hass.config.path("camera-alerts", "describe.py")).with_name("state.py"))
            status, out = await _ask(script, e["key"], image)
            if status == 3 and out.get("warning"):
                await hass.services.async_call("notify", settings.get("notify", "pushover"),
                                               {"title": "Camera state", "message": out["warning"]})
            if status != 0:
                log.warning("State %s (%s): state.py exited %s", e["key"], why, status)
                return
            at = dt_util.utcnow()
            for fact, v in (out.get("facts") or {}).items():
                async_dispatcher_send(hass, f"{SIGNAL}_{fact}", v | {"checked": at, "camera": e["key"]})
            log.info("State %s (%s): %s", e["key"], why,
                     ", ".join(f"{k} {v['says']} {v['p']:.0%}" for k, v in (out.get("facts") or {}).items()))
        finally:
            busy.discard(e["key"])

    async def _start() -> None:
        settings = await hass.async_add_executor_job(_read)
        found, errors = looks(settings)
        for err in errors:
            log.error("%s: %s", SETTINGS_FILE, err)
        if not found:
            return
        opts, host, reg = options(settings), config_entry.runtime_data.host, er.async_get(hass)

        def _entity(domain: str, ch: int, key: str) -> str | None:
            return next(filter(None, (reg.async_get_entity_id(domain, DOMAIN, u) for u in unique_ids(host, ch, key))), None)

        cams = {}
        for e in found:
            if e["channel"] in host.api.channels:
                cams[e["key"]] = (e, e["channel"])
            else:
                log.error("%s: %s: the NVR has no channel %s", SETTINGS_FILE, e["key"], e["channel"])

        def _go(e: dict, camera, why: str) -> None:
            config_entry.async_create_background_task(hass, _look(settings, e, camera, why), f"reolink state {e['key']}")

        @callback
        def _tick(now) -> None:
            for e, camera in cams.values():
                if due(last.get(e["key"]), opts, dt_util.as_local(now)):
                    _go(e, camera, "scheduled")

        config_entry.async_on_unload(async_track_time_interval(hass, _tick, timedelta(minutes=1)))
        _tick(dt_util.utcnow())

        vehicles = {}
        for e, camera in cams.values():
            if (e["after_vehicle"] if e["after_vehicle"] is not None else opts["after_vehicle"]) and (sensor := _entity("binary_sensor", e["channel"], "vehicle")):
                vehicles.setdefault(sensor, []).append((e, camera))

        @callback
        def _moved(event) -> None:
            old, new = event.data["old_state"], event.data["new_state"]
            if new is None or new.state != "on" or old is None or old.state == "on":
                return
            for e, camera in vehicles.get(new.entity_id, []):
                if e["key"] in pending:  # one extra look per burst of traffic
                    continue

                @callback
                def _later(_now, e=e, camera=camera) -> None:
                    pending.pop(e["key"], None)
                    seen = last.get(e["key"])
                    if seen is None or dt_util.utcnow() - seen >= timedelta(minutes=opts["gap"]):
                        _go(e, camera, "a vehicle moved")
                wait = e["after_vehicle"] if e["after_vehicle"] is not None else opts["after_vehicle"]
                pending[e["key"]] = async_call_later(hass, wait, _later)

        pending: dict = {}  # entry -> cancel its extra look
        config_entry.async_on_unload(lambda: [cancel() for cancel in pending.values()])
        if vehicles:
            config_entry.async_on_unload(async_track_state_change_event(hass, list(vehicles), _moved))
        log.info("Camera state on: %s", ", ".join(f"{k} ({', '.join(e['facts'])})" for k, (e, _) in cams.items()))

    config_entry.async_create_background_task(hass, _start(), "reolink state setup")


async def async_state_sensors(hass, config_entry) -> list:
    """One sensor per fact in the settings: yes, no or not sure, keeping its last answer."""
    import yaml

    from homeassistant.components.sensor import SensorEntity
    from homeassistant.core import callback
    from homeassistant.helpers.dispatcher import async_dispatcher_connect
    from homeassistant.helpers.restore_state import RestoreEntity

    from .tuning import SETTINGS_FILE

    def _read() -> dict:
        try:
            with open(hass.config.path(SETTINGS_FILE)) as f:
                return yaml.safe_load(f) or {}
        except FileNotFoundError:
            return {}

    found, _ = looks(await hass.async_add_executor_job(_read))
    host_id = config_entry.runtime_data.host.unique_id

    class Fact(SensorEntity, RestoreEntity):
        _attr_should_poll = False
        _attr_icon = "mdi:cctv"

        def __init__(self, fact: str, camera: str) -> None:
            self._fact = fact
            self._attr_unique_id = f"{host_id}_state_{fact}"
            self._attr_name = fact.replace("_", " ").capitalize()
            self.entity_id = f"sensor.{fact}"
            self._attr_extra_state_attributes = {"camera": camera}

        async def async_added_to_hass(self) -> None:
            await super().async_added_to_hass()
            if old := await self.async_get_last_state():
                self._attr_native_value = old.state if old.state not in ("unknown", "unavailable") else None
                self._attr_extra_state_attributes = dict(old.attributes) | self._attr_extra_state_attributes
            self.async_on_remove(async_dispatcher_connect(self.hass, f"{SIGNAL}_{self._fact}", self._got))

        @callback
        def _got(self, v: dict) -> None:
            self._attr_native_value = v["says"]
            self._attr_extra_state_attributes = {"camera": v["camera"], "probability": v["p"],
                                                 "checked": v["checked"].isoformat()}
            self.async_write_ha_state()

    return [Fact(f, e["key"]) for e in found for f in e["facts"]]


if __name__ == "__main__":  # python3 states.py
    found, errors = looks({"cameras": {
        "garage": {"channel": 0, "state": {"questions": {"car": "?"}, "facts": {"car_in": "car"}}},
        "door": {"channel": 5, "state": {"questions": {"c": "?"}, "facts": {"out_front": "c", "car_in": "c"}}},
        "attic": {"state": {"questions": {"x": "?"}, "facts": {"x": "x"}}},
        "yard": {"channel": 1, "state": {"questions": {"x": "?"}}},
        "shed": {"channel": 3, "push": ["person"]},
    }})
    assert [e["key"] for e in found] == ["garage", "door"] and found[1]["facts"] == ["out_front", "car_in"]
    assert found[0]["after_vehicle"] is None, "the camera's own, else state_checks'"
    assert len(errors) == 3 and "channel" in errors[0] and "both" in errors[1] and "car_in" in errors[2], errors
    assert looks(None) == ([], [])

    o = options({"state_checks": {"night": {"from": "22:00", "to": "06:00", "every": 60}}})
    assert o["every"] == 15 and o["gap"] == 5
    day, late, early = datetime(2026, 12, 1, 15, 0), datetime(2026, 12, 1, 23, 0), datetime(2026, 12, 2, 5, 59)
    assert every(o, day) == timedelta(minutes=15)
    assert every(o, late) == every(o, early) == timedelta(minutes=60), "the night spans midnight"
    assert every(o, datetime(2026, 12, 2, 6, 0)) == timedelta(minutes=15)
    o2 = options({"state_checks": {"night": {"from": "01:00", "to": "05:00", "every": 30}}})
    assert every(o2, datetime(2026, 12, 2, 2, 0)) == timedelta(minutes=30) and every(o2, late) == timedelta(minutes=15)
    assert due(None, o, day) and not due(day - timedelta(minutes=14), o, day) and due(day - timedelta(minutes=15), o, day)
    assert not due(late - timedelta(minutes=30), o, late), "hourly at night"
    print("ok")
