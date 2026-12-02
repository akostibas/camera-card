"""Described alerts on a real Home Assistant event bus, with the NVR, keyframes, model and Pushover faked. Free.

  uv run --no-project --python 3.14 --with homeassistant==2026.11.3 --with reolink-aio==0.23.0 \
      --with numpy --with av --with PyTurboJPEG --with ha-ffmpeg python custom_components/test_pushes.py
A real bus runs a handler not marked @callback in a worker thread: a fake one hid that, and no alert went out.
"""
import asyncio
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from homeassistant.core import HomeAssistant, SupportsResponse  # noqa: E402
from homeassistant.helpers import entity_registry as er  # noqa: E402

from custom_components.reolink import prefs, pushes  # noqa: E402

SETTINGS = """
notify: phone
dashboard: cams/0
describer: {describer}
cameras:
  door: {{channel: 5, push: [visitor], clip: false, priority: 1, cooldown: 0}}
  yard: {{channel: 1, push: [Person], clip_seconds: 1, cooldown: 1}}
"""
DESCRIBER = """import json, sys
print(json.dumps({"text": "A man is " + sys.argv[4] + " here.", "seen": {"person": "yes"}}))
"""


async def main() -> None:
    with tempfile.TemporaryDirectory() as d:
        Path(d, "describe.py").write_text(DESCRIBER)
        Path(d, "camera_alerts.yaml").write_text(SETTINGS.format(describer=Path(d, "describe.py")))
        hass = HomeAssistant(d)
        pushes.WRITE = 0
        api = SimpleNamespace(channels=[1, 5], is_nvr=True, supported=lambda ch, f: True, camera_uid=lambda ch: f"UID{ch}")
        entry = SimpleNamespace(runtime_data=SimpleNamespace(host=SimpleNamespace(unique_id="NVR", api=api)),
                                async_create_background_task=lambda hass, coro, name: hass.async_create_background_task(coro, name),
                                async_on_unload=lambda f: None)
        ids = {("binary_sensor", "NVR_UID5_visitor"): "binary_sensor.door_visitor",
               ("binary_sensor", "NVR_UID1_person"): "binary_sensor.yard_person",
               ("camera", "NVR_UID1_sub"): "camera.yard_fluent"}
        er.async_get = lambda hass: SimpleNamespace(async_get_entity_id=lambda dom, plat, uid: ids.get((dom, uid)))

        calls: list = []

        def service(name, reply=None):
            def handle(call):
                calls.append((name, dict(call.data)))
                return reply(call) if reply else None
            return handle
        only = SupportsResponse.ONLY
        hass.services.async_register("reolink", "tuning_verdict", service("verdict", lambda c: {"push": True, "tuning": False}), supports_response=only)
        hass.services.async_register("reolink", "save_keyframes", service("frames", lambda c: {"files": [f"{d}/k.jpg"]}), supports_response=only)
        hass.services.async_register("reolink", "keep_description", service("keep"))
        hass.services.async_register("notify", "phone", service("notify"))
        hass.services.async_register("notify", "mobile_app_pocket", service("app"))
        asked = []

        async def targets(hass, ch, kind):  # someone pushes the doorbell to their phone; nobody pushes the yard
            asked.append((ch, kind))
            return ["mobile_app_pocket"] if kind == "doorbell" else []
        prefs.async_push_targets = targets
        pushes.async_setup_pushes(hass, entry)
        for _ in range(100):  # setup is a background task, which async_block_till_done doesn't wait for
            if hass.bus.async_listeners().get("state_changed"):
                break
            await asyncio.sleep(0.05)

        async def fire(eid, wait):
            """Calls made within `wait` seconds, returning as soon as the alert's last step (keep) is done."""
            calls.clear()
            hass.states.async_set(eid, "off")
            await hass.async_block_till_done()
            hass.states.async_set(eid, "on")
            for _ in range(int(wait * 20)):
                if any(n == "keep" for n, _ in calls):
                    break
                await asyncio.sleep(0.05)
            return list(calls)

        got = await fire("binary_sensor.door_visitor", 15)
        sent = [c for n, c in got if n == "notify"]
        assert sent and sent[0]["title"] == "Door" and sent[0]["message"] == "A man is Visitor here." \
            and sent[0]["data"]["priority"] == 1, got
        assert [n for n, _ in got] == ["verdict", "notify", "app", "keep"], "snapshot only: no footage wait"
        app = got[2][1]
        assert asked[-1] == (5, "doorbell") and app["message"] == "A man is Visitor here." \
            and app["data"] == {"push": {"interruption-level": "time-sensitive"}}, app  # no camera here: no picture or page

        asked.clear()
        prefs.async_push_targets = None  # broken lookup: the alert still goes out and the card still gets its words
        got = await fire("binary_sensor.door_visitor", 15)
        assert [n for n, _ in got] == ["verdict", "notify", "keep"], got
        prefs.async_push_targets = targets

        got = await fire("binary_sensor.yard_person", 15)
        assert [n for n, _ in got] == ["frames", "verdict", "notify", "keep"], got
        assert got[2][1]["data"]["url"] == "homeassistant://navigate/cams/0?live=camera.yard_fluent"
        assert asked[-1] == (1, "person"), "nobody pushes yard people: no app call"
        assert await fire("binary_sensor.yard_person", 0.3) == [], "inside the cooldown: dropped"
        await asyncio.sleep(1.2)  # the cooldown is over
        assert await fire("binary_sensor.yard_person", 15), "after the cooldown: alerts again"
        await hass.async_stop(force=True)
    print("ok")


asyncio.run(main())
