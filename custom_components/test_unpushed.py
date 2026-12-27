"""Unpushed detections on a real Home Assistant event bus, with the NVR, keyframes and model faked. Free.

  uv run --no-project --python 3.14 --with homeassistant==2026.12.2 --with reolink-aio==0.23.3 \
      --with numpy --with av --with PyTurboJPEG --with ha-ffmpeg python custom_components/test_unpushed.py
(the versions in reolink/manifest.json). Slow to install the first time, so not a pre-commit hook.
"""
import asyncio
import json
import sys
import tempfile
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from homeassistant.core import HomeAssistant, SupportsResponse  # noqa: E402
from homeassistant.helpers import entity_registry as er  # noqa: E402

import custom_components.reolink.util as util  # noqa: E402
from custom_components.reolink import prefs, unpushed  # noqa: E402

SETTINGS = """
notify: phone
describer: {describer}
views:
  door: {{camera: Doorbell}}
  street: {{camera: Doorbell, watch: [person], captions: {{person: 1}}}}
  shed: {{camera: Shed}}
"""
# prints what it was asked, as the text: --anyway shows when Auto-Tune paid for the call
DESCRIBER = """import json, sys
a = sys.argv[1:]
status = 3 if "limit" in a else 0
print(json.dumps({"text": " ".join(a[:a.index("--json")] + a[a.index("--json") + 2:]), "seen": {"person": "no", "vehicle": "yes", "animal": None}}))
sys.exit(status)
"""


async def main() -> None:
    with tempfile.TemporaryDirectory() as d:
        Path(d, "describe.py").write_text(DESCRIBER)
        Path(d, "camera_alerts.yaml").write_text(SETTINGS.format(describer=Path(d, "describe.py")))
        hass = HomeAssistant(d)
        unpushed.WRITE = 0
        api = SimpleNamespace(channels=[3, 5], camera_uid=lambda ch: f"UID{ch}", camera_name=lambda ch: {3: "Shed", 5: "Doorbell", 9: "Limit"}[ch],
                              ai_supported=lambda ch, t: True, is_doorbell=lambda ch: ch == 5)
        unpushed.TUNE_SECONDS = 1
        util.get_host = lambda hass, entry_id: SimpleNamespace(unique_id="NVR", api=api)
        hass.config_entries = SimpleNamespace(async_loaded_entries=lambda domain: [SimpleNamespace(entry_id="e")])
        # entity registry, faked: {entity_id: unique_id}, as ReolinkChannelCoordinatorEntity names them
        uids = {"doorbell_person": "NVR_UID5_person", "doorbell_visitor": "NVR_UID5_visitor",
                "doorbell_motion": "NVR_UID5_motion", "shed_pet": "NVR_3_pet", "shed_person": "NVR_UID3_person"}
        er.async_get = lambda hass: SimpleNamespace(async_get=lambda eid: SimpleNamespace(
            platform="reolink", unique_id=uids[eid.removeprefix("binary_sensor.")])
            if eid.removeprefix("binary_sensor.") in uids else None)

        calls: list = []
        tuning = {"tuned": False, "judge": True}

        def service(name, reply=None):
            def handle(call):
                calls.append((name, dict(call.data)))
                return reply(call) if reply else None
            return handle
        sr = SupportsResponse
        hass.services.async_register("reolink", "tuning_verdict", service("verdict", lambda c: dict(tuning)), supports_response=sr.ONLY)
        hass.services.async_register("reolink", "save_keyframes", service("frames", lambda c: {"files": [f"{d}/{c.data['channel']}.jpg"]}), supports_response=sr.ONLY)
        hass.services.async_register("reolink", "keep_description", service("keep"))
        hass.services.async_register("notify", "phone", service("notify"))
        async def targets(hass, view, kind, at=None):  # someone pushes the door's bell and the shed's people
            return ["mobile_app_pocket"] if (view["key"], kind) in {("door", "doorbell"), ("shed", "person")} else []
        prefs.async_push_targets = targets

        async def quiet(hass, view, kind):
            return "hours" if view["key"] == "shed" else "nobody"
        prefs.async_quiet = quiet
        unpushed.async_setup_unpushed(hass)

        async def fire(eid, wait=2.5, times=1):
            calls.clear()
            for _ in range(times):
                hass.states.async_set(f"binary_sensor.{eid}", "off")
                await hass.async_block_till_done()
                hass.states.async_set(f"binary_sensor.{eid}", "on")
                await asyncio.sleep(0.1)
            await asyncio.sleep(wait)
            await hass.async_block_till_done()
            return [(n, c["judge"] if "judge" in c else c.get("text") or c.get("message") or c.get("vehicle") or c.get("focus")) for n, c in calls]

        assert await fire("doorbell_visitor", 0.2) == [("verdict", None)], "pushed: left to the alert"
        assert await fire("doorbell_motion", 0.2) == [("verdict", None)], "the door view doesn't describe motion"
        got = await fire("doorbell_person", times=2)
        assert got == [("verdict", None), ("verdict", None), ("frames", "binary_sensor.doorbell_person"),
                       ("keep", f"--unpushed street Person {d}/5.jpg")], "the street view's, once inside the same footage"
        assert calls[-1][1]["why"] == {"view": "street", "kind": "person", "alert": "nobody", "look": "caption"}, "why (#24)"
        span = calls[2][1]
        assert (span["end"] - span["start"]).total_seconds() == 6 + 1 and calls[-1][1]["time"] - span["start"] == timedelta(seconds=6), \
            "from before the detection (#67), while the words stay on it"

        tuning["tuned"] = True
        got = await fire("shed_pet")
        assert got == [("verdict", None), ("frames", "binary_sensor.shed_pet"), ("verdict", True),
                       ("verdict", "yes"), ("keep", f"--unpushed --anyway shed Animal {d}/3.jpg")], got
        assert await fire("shed_person", 0.2) == [("verdict", None)]
        tuning["judge"] = False
        await asyncio.sleep(1)  # past the last shed footage
        got = await fire("shed_pet")
        assert got == [("verdict", None), ("frames", "binary_sensor.shed_pet"), ("verdict", True), ("keep", None)], got
        assert calls[-1][1]["why"] == {"view": "shed", "kind": "animal", "alert": "hours", "look": "none"}, "not described, and why"

        tuning.update(tuned=False)
        Path(d, "camera_alerts.yaml").write_text(SETTINGS.format(describer=Path(d, "describe.py")).replace(
            "  shed:", "  limit: {camera: Limit, captions: {motion: 1}}\n  shed:"))
        api.channels.append(9)
        uids["limit_motion"] = "NVR_9_motion"
        got = await fire("limit_motion")
        assert got[-1][0] == "notify", "the day's limit reached: warned, nothing kept"

        hass.states.async_set("binary_sensor.not_ours", "on")
        await hass.async_block_till_done()
        await hass.async_stop(force=True)
    print("ok")


asyncio.run(main())
